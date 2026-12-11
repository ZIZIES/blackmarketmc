#!/usr/bin/env python3
"""
mcrender.py - render Minecraft item icons and "opened shulker box" screenshots straight
from the textures/models inside a Minecraft client jar (26.x item-definition format).

library:
    from mcrender import Renderer
    r = Renderer("/path/to/26.3.jar")
    r.icon("netherite_sword", enchanted=True, scale=2)        # PIL RGBA, 32x32
    r.slot_grid(slots, scale=2)                                # 9x3 slot area only
    r.shulker_gui(slots, title="Shulker Box", color="red", scale=2)
        slots = [{"s": 0-26, "id": "end_crystal", "c": 64, "e": True, "tint": "#FF0000"}, ...]

cli:
    python3 tools/mcrender.py --jar JAR icons OUTDIR id1 id2 ...
    python3 tools/mcrender.py --jar JAR catalog site/catalog.json OUTDIR

how it works (mirrors the vanilla client, checked against the 26.3 bytecode):
  * items/<id>.json is walked (select/condition/range_dispatch/composite pick the GUI case or
    the fallback) down to "model" and "special" leaves.
  * item/generated models are flat: layer0..N composited at 16x16 with tint sources.
  * models with elements are rasterized in 3D (tiny numpy z-buffer rasterizer, nearest
    texel sampling, alpha-test 0.1) using the display.gui transform from the parent chain.
    face shading uses the exact vanilla GUI lights (Lighting.ITEMS_3D / ITEMS_FLAT and
    light.glsl: 0.4 ambient + 0.6 * two directional lights) so a full block comes out as
    top 1.0 / left 0.65 / right 0.40, same as in game.
  * "special" models (shulker boxes, chests, heads, shield, banner, conduit, pot) are rebuilt
    from the entity textures with the same cuboids/UV layout as the vanilla ModelPart code.
  * the enchant glint is the vanilla glint texture added with the vanilla glint blend
    (dst + src*src) at a fixed offset, so output is deterministic.
"""

import argparse
import io
import json
import logging
import math
import os
import sys
import zipfile

import numpy as np
from PIL import Image

log = logging.getLogger("mcrender")

NS = "minecraft:"
ASSETS = "assets/minecraft/"


def _strip(s):
    if isinstance(s, str) and s.startswith(NS):
        return s[len(NS):]
    return s


# ---------------------------------------------------------------- colors

# DyeColor texture diffuse colors (vanilla)
DYE_COLORS = {
    "white": 0xF9FFFE, "orange": 0xF9801D, "magenta": 0xC74EBD, "light_blue": 0x3AB3DA,
    "yellow": 0xFED83D, "lime": 0x80C71F, "pink": 0xF38BAA, "gray": 0x474F52,
    "light_gray": 0x9D9D97, "cyan": 0x169C9C, "purple": 0x8932B8, "blue": 0x3C44AA,
    "brown": 0x835432, "green": 0x5E7C16, "red": 0xB02E26, "black": 0x1D1D21,
}
DYES = list(DYE_COLORS)

# items that always render with the enchant glint in game (enchantment_glint_override)
INTRINSIC_GLINT = {
    "enchanted_golden_apple", "experience_bottle", "written_book", "nether_star",
    "enchanted_book", "end_crystal", "debug_stick",
}

DEFAULT_POTION = 0x385DC6       # items/potion.json default (-13083194)
TITLE_COLOR = 0x404040
GLINT_STRENGTH = 0.8           # vanilla blend is dst + src*src; 0.8 ~ a typical animation frame


def _rgb_int(c):
    """int / '#RRGGBB' / 'RRGGBB' / dye name / (r,g,b) -> 0xRRGGBB int, or None."""
    if c is None:
        return None
    if isinstance(c, bool):
        return None
    if isinstance(c, int):
        return c & 0xFFFFFF
    if isinstance(c, float):
        return int(c) & 0xFFFFFF
    if isinstance(c, (tuple, list)) and len(c) >= 3:
        if all(isinstance(v, float) and v <= 1.0 for v in c[:3]):
            return (int(c[0] * 255) << 16) | (int(c[1] * 255) << 8) | int(c[2] * 255)
        return (int(c[0]) << 16) | (int(c[1]) << 8) | int(c[2])
    if isinstance(c, str):
        s = c.strip().lower()
        if s in DYE_COLORS:
            return DYE_COLORS[s]
        s = s.lstrip("#")
        if s.startswith("0x"):
            s = s[2:]
        try:
            return int(s, 16) & 0xFFFFFF
        except ValueError:
            return None
    return None


def _rgb_f(c):
    """color -> np.float32[3] in 0..1"""
    i = _rgb_int(c)
    if i is None:
        return None
    return np.array([(i >> 16) & 255, (i >> 8) & 255, i & 255], np.float32) / 255.0


# ---------------------------------------------------------------- matrices

def _rx(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0, 0], [0, c, -s, 0], [0, s, c, 0], [0, 0, 0, 1]], float)


def _ry(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s, 0], [0, 1, 0, 0], [-s, 0, c, 0], [0, 0, 0, 1]], float)


def _rz(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0, 0], [s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]], float)


def _tr(x, y, z):
    m = np.eye(4)
    m[:3, 3] = (x, y, z)
    return m


def _sc(x, y=None, z=None):
    if y is None:
        y = z = x
    return np.diag([x, y, z, 1.0])


def _quat(q):
    x, y, z, w = (float(v) for v in q)
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = x / n, y / n, z / n, w / n
    m = np.eye(4)
    m[:3, :3] = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    return m


def _axis_angle(axis, angle):
    ax = np.array(axis, float)
    n = np.linalg.norm(ax)
    if n == 0:
        return np.eye(4)
    ax /= n
    s = math.sin(angle / 2)
    return _quat((ax[0] * s, ax[1] * s, ax[2] * s, math.cos(angle / 2)))


def _rotation(r):
    if r is None:
        return np.eye(4)
    if isinstance(r, dict):          # axis-angle {"axis": [x,y,z], "angle": radians}
        return _axis_angle(r.get("axis", [0, 1, 0]), float(r.get("angle", 0)))
    if isinstance(r, (list, tuple)):
        if len(r) == 4:
            return _quat(r)
        if len(r) == 3:              # euler degrees, XYZ
            return _rx(math.radians(r[0])) @ _ry(math.radians(r[1])) @ _rz(math.radians(r[2]))
    return np.eye(4)


def _transformation(t):
    """item-definition "transformation" (com.mojang.math.Transformation) -> 4x4"""
    if t is None:
        return np.eye(4)
    if isinstance(t, (list, tuple)) and len(t) == 16:
        return np.array(t, float).reshape(4, 4)
    tr = t.get("translation", [0, 0, 0])
    sc = t.get("scale", [1, 1, 1])
    return _tr(*tr) @ _rotation(t.get("left_rotation")) @ _sc(*sc) @ _rotation(t.get("right_rotation"))


def _display_matrix(d):
    """ItemTransform.apply for the gui context: T(t/16) * Rxyz * S * T(-0.5)"""
    if not d:
        return _tr(-0.5, -0.5, -0.5)
    r = d.get("rotation", [0, 0, 0])
    t = [max(-80.0, min(80.0, float(v))) / 16.0 for v in d.get("translation", [0, 0, 0])]
    s = [max(-4.0, min(4.0, float(v))) for v in d.get("scale", [1, 1, 1])]
    rot = _rx(math.radians(r[0])) @ _ry(math.radians(r[1])) @ _rz(math.radians(r[2]))
    return _tr(*t) @ rot @ _sc(*s) @ _tr(-0.5, -0.5, -0.5)


# ---------------------------------------------------------------- vanilla GUI lighting

def _norm3(v):
    v = np.array(v, float)
    return v / np.linalg.norm(v)


_DIFFUSE_0 = _norm3((0.2, 1.0, -0.7))
_DIFFUSE_1 = _norm3((-0.2, 1.0, 0.7))
# Lighting.ITEMS_3D: scaling(1,-1,1).rotateYXZ(1.0821041, 3.2375858, 0).rotateYXZ(-pi/8, 3pi/4, 0)
_M3D = (np.diag([1.0, -1.0, 1.0]) @ _ry(1.0821041)[:3, :3] @ _rx(3.2375858)[:3, :3]
        @ _ry(-0.3926991)[:3, :3] @ _rx(2.3561945)[:3, :3])
LIGHTS_3D = (_M3D @ _DIFFUSE_0, _M3D @ _DIFFUSE_1)
# Lighting.ITEMS_FLAT: rotationY(-pi/8).rotateX(3pi/4)
_MFLAT = _ry(-0.3926991)[:3, :3] @ _rx(2.3561945)[:3, :3]
LIGHTS_FLAT = (_MFLAT @ _DIFFUSE_0, _MFLAT @ _DIFFUSE_1)


def _shade(n, lights):
    """light.glsl minecraft_mix_light. n = view-space normal (y up); GUI pose flips y."""
    nn = np.array([n[0], -n[1], n[2]])
    l0, l1 = lights
    return min(1.0, 0.6 * (max(0.0, float(l0 @ nn)) + max(0.0, float(l1 @ nn))) + 0.4)


# ---------------------------------------------------------------- rasterizer

class _Quad:
    __slots__ = ("pos", "uv", "tex", "tint", "normal", "translucent")

    def __init__(self, pos, uv, tex, tint, normal, translucent=False):
        self.pos = np.asarray(pos, float)          # (4,3) model units (1 = one block)
        self.uv = np.asarray(uv, float)            # (4,2) texel coords
        self.tex = tex                             # (H,W,4) float32
        self.tint = tint                           # np.float32[3] or None
        self.normal = np.asarray(normal, float)    # model-space outward normal
        self.translucent = translucent


def _draw_tri(col, dep, xs, ys, zs, uv, tex, mult, blend):
    S = col.shape[0]
    x0 = max(int(math.floor(xs.min())), 0)
    x1 = min(int(math.ceil(xs.max())), S - 1)
    y0 = max(int(math.floor(ys.min())), 0)
    y1 = min(int(math.ceil(ys.max())), S - 1)
    if x0 > x1 or y0 > y1:
        return
    ax, ay, bx, by, cx, cy = xs[0], ys[0], xs[1], ys[1], xs[2], ys[2]
    area = (bx - ax) * (cy - ay) - (cx - ax) * (by - ay)
    if abs(area) < 1e-9:
        return
    X, Y = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
    w0 = ((bx - X) * (cy - Y) - (cx - X) * (by - Y)) / area
    w1 = ((cx - X) * (ay - Y) - (ax - X) * (cy - Y)) / area
    w2 = 1.0 - w0 - w1
    eps = -1e-7
    m = (w0 >= eps) & (w1 >= eps) & (w2 >= eps)
    if not m.any():
        return
    z = w0 * zs[0] + w1 * zs[1] + w2 * zs[2]
    sdep = dep[y0:y1 + 1, x0:x1 + 1]
    scol = col[y0:y1 + 1, x0:x1 + 1]
    m &= z >= sdep - 1e-6
    if not m.any():
        return
    ry, rx = np.nonzero(m)
    W0, W1, W2 = w0[ry, rx], w1[ry, rx], w2[ry, rx]
    u = W0 * uv[0, 0] + W1 * uv[1, 0] + W2 * uv[2, 0]
    v = W0 * uv[0, 1] + W1 * uv[1, 1] + W2 * uv[2, 1]
    H, W = tex.shape[:2]
    tu = np.clip(np.floor(u), 0, W - 1).astype(np.intp)
    tv = np.clip(np.floor(v), 0, H - 1).astype(np.intp)
    texel = tex[tv, tu]
    keep = texel[:, 3] >= 0.1
    if not keep.any():
        return
    ry, rx, texel = ry[keep], rx[keep], texel[keep]
    rgb = texel[:, :3] * mult
    if blend:
        a = texel[:, 3:4]
        scol[ry, rx, :3] = rgb * a + scol[ry, rx, :3] * (1 - a)
        scol[ry, rx, 3] = a[:, 0] + scol[ry, rx, 3] * (1 - a[:, 0])
    else:
        scol[ry, rx, :3] = rgb
        scol[ry, rx, 3] = 1.0
        sdep[ry, rx] = z[ry, rx]


def _rasterize(groups, S):
    """groups: [(quads, M 4x4 model->view, lights)] -> (S,S,4) float32 straight alpha"""
    col = np.zeros((S, S, 4), np.float32)
    dep = np.full((S, S), -np.inf)
    opaque, transl = [], []
    for quads, M, lights in groups:
        L = M[:3, :3]
        try:
            NM = np.linalg.inv(L).T
        except np.linalg.LinAlgError:
            continue
        for q in quads:
            n = NM @ q.normal
            ln = np.linalg.norm(n)
            if ln < 1e-12:
                continue
            n = n / ln
            if n[2] <= 1e-6:          # back face (vanilla culls)
                continue
            p = q.pos @ L.T + M[:3, 3]
            mult = np.float32(_shade(n, lights))
            if q.tint is not None:
                mult = q.tint * mult
            xs = S * 0.5 + S * p[:, 0]
            ys = S * 0.5 - S * p[:, 1]
            item = (xs, ys, p[:, 2], q, mult)
            (transl if q.translucent else opaque).append(item)
    for xs, ys, zs, q, mult in opaque:
        for a, b, c in ((0, 1, 2), (0, 2, 3)):
            idx = [a, b, c]
            _draw_tri(col, dep, xs[idx], ys[idx], zs[idx], q.uv[idx], q.tex, mult, False)
    transl.sort(key=lambda it: it[2].mean())
    for xs, ys, zs, q, mult in transl:
        for a, b, c in ((0, 1, 2), (0, 2, 3)):
            idx = [a, b, c]
            _draw_tri(col, dep, xs[idx], ys[idx], zs[idx], q.uv[idx], q.tex, mult, True)
    return col


def _over(dst, src):
    """straight-alpha 'over' compositing of float RGBA arrays"""
    sa = src[..., 3:4]
    da = dst[..., 3:4]
    oa = sa + da * (1 - sa)
    rgb = np.where(oa > 0, (src[..., :3] * sa + dst[..., :3] * da * (1 - sa)) / np.maximum(oa, 1e-8), 0)
    return np.concatenate([rgb, oa], axis=-1).astype(np.float32)


def _resize_nearest(a, w, h):
    H, W = a.shape[:2]
    if (W, H) == (w, h):
        return a
    yi = (np.arange(h) * H // h).astype(np.intp)
    xi = (np.arange(w) * W // w).astype(np.intp)
    return a[yi][:, xi]


# ---------------------------------------------------------------- block model faces

_FACE_VERTS = {   # FaceInfo vertex order; (x0,y0,z0)=from (x1,y1,z1)=to
    "down": lambda a, b: [(a[0], a[1], b[2]), (a[0], a[1], a[2]), (b[0], a[1], a[2]), (b[0], a[1], b[2])],
    "up": lambda a, b: [(a[0], b[1], a[2]), (a[0], b[1], b[2]), (b[0], b[1], b[2]), (b[0], b[1], a[2])],
    "north": lambda a, b: [(b[0], b[1], a[2]), (b[0], a[1], a[2]), (a[0], a[1], a[2]), (a[0], b[1], a[2])],
    "south": lambda a, b: [(a[0], b[1], b[2]), (a[0], a[1], b[2]), (b[0], a[1], b[2]), (b[0], b[1], b[2])],
    "west": lambda a, b: [(a[0], b[1], a[2]), (a[0], a[1], a[2]), (a[0], a[1], b[2]), (a[0], b[1], b[2])],
    "east": lambda a, b: [(b[0], b[1], b[2]), (b[0], a[1], b[2]), (b[0], a[1], a[2]), (b[0], b[1], a[2])],
}
_FACE_NORMAL = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1),
                "south": (0, 0, 1), "west": (-1, 0, 0), "east": (1, 0, 0)}


def _default_uv(d, f, t):
    if d == "down":
        return [f[0], 16 - t[2], t[0], 16 - f[2]]
    if d == "up":
        return [f[0], f[2], t[0], t[2]]
    if d == "north":
        return [16 - t[0], 16 - t[1], 16 - f[0], 16 - f[1]]
    if d == "south":
        return [f[0], 16 - t[1], t[0], 16 - f[1]]
    if d == "west":
        return [f[2], 16 - t[1], t[2], 16 - f[1]]
    return [16 - t[2], 16 - t[1], 16 - f[2], 16 - f[1]]   # east


# ---------------------------------------------------------------- entity cuboids

def _ebox(tex, u, v, x, y, z, w, h, d, inflate=0.0, mirror=False, skip=()):
    """ModelPart.Cube: box at (x,y,z) size (w,h,d) px with texOffs (u,v). returns quads in px."""
    g = inflate
    x1, y1, z1 = x - g, y - g, z - g
    x2, y2, z2 = x + w + g, y + h + g, z + d + g
    if mirror:
        x1, x2 = x2, x1
    P = {19: (x1, y1, z1), 20: (x2, y1, z1), 21: (x2, y2, z1), 22: (x1, y2, z1),
         23: (x1, y1, z2), 24: (x2, y1, z2), 25: (x2, y2, z2), 26: (x1, y2, z2)}
    U = [u, u + d, u + d + w, u + d + w + w, u + d + w + d, u + d + w + d + w]
    V = [v, v + d, v + d + h]
    faces = {
        "down": ([24, 23, 19, 20], (U[1], V[0], U[2], V[1])),
        "up": ([21, 22, 26, 25], (U[2], V[1], U[3], V[0])),
        "west": ([19, 23, 26, 22], (U[0], V[1], U[1], V[2])),
        "north": ([20, 19, 22, 21], (U[1], V[1], U[2], V[2])),
        "east": ([24, 20, 21, 25], (U[2], V[1], U[4], V[2])),
        "south": ([23, 24, 25, 26], (U[4], V[1], U[5], V[2])),
    }
    out = []
    for name, (vi, (u1, v1, u2, v2)) in faces.items():
        if name in skip:
            continue
        n = list(_FACE_NORMAL[name])
        if mirror and name in ("west", "east"):
            n[0] = -n[0]
        out.append(_Quad([P[i] for i in vi], [(u2, v1), (u1, v1), (u1, v2), (u2, v2)], tex, None, n))
    return out


def _part(quads, offset=(0, 0, 0), rot=(0, 0, 0), scale=1.0, parent=None):
    """PartPose: translate(offset/16) * rotationZYX(z,y,x) * scale; cube px -> block units"""
    m = _tr(offset[0] / 16, offset[1] / 16, offset[2] / 16) @ _rz(rot[2]) @ _ry(rot[1]) @ _rx(rot[0]) @ _sc(scale)
    if parent is not None:
        m = parent @ m
    return m, quads


def _bake_parts(parts):
    out = []
    for m, quads in parts:
        L, t = m[:3, :3], m[:3, 3]
        NM = np.linalg.inv(L).T
        for q in quads:
            out.append(_Quad((q.pos / 16.0) @ L.T + t, q.uv, q.tex, q.tint, NM @ q.normal, q.translucent))
    return out


# ---------------------------------------------------------------- font

class _Font:
    def __init__(self, r):
        self.glyphs = {}      # ch -> (mask bool HxW, advance, top)
        self.advances = {" ": 4}
        sp = r._json(ASSETS + "font/include/space.json")
        if sp:
            for p in sp.get("providers", []):
                if p.get("type") == "space":
                    self.advances.update(p.get("advances", {}))
        d = r._json(ASSETS + "font/include/default.json")
        provs = d.get("providers", []) if d else []
        if not provs:
            provs = [{"type": "bitmap", "file": "minecraft:font/ascii.png", "ascent": 7, "chars": None}]
        for p in provs:
            if p.get("type") != "bitmap":
                continue
            try:
                self._load(r, p)
            except Exception as e:     # never fatal
                log.warning("font provider %s: %s", p.get("file"), e)

    def _load(self, r, p):
        path = ASSETS + "textures/" + _strip(p["file"])
        tex = r._tex_path(path, first_frame=False)
        if tex is None:
            return
        alpha = tex[..., 3] > 0
        rows = p.get("chars")
        if rows is None:
            rows = ["".join(chr(c * 16 + i) for i in range(16)) for c in range(16)]
        nrows, ncols = len(rows), max(len(x) for x in rows)
        ch, cw = alpha.shape[0] // nrows, alpha.shape[1] // ncols
        height = p.get("height", 8)
        ascent = p.get("ascent", 7)
        scale = height / ch
        for ri, row in enumerate(rows):
            for ci, c in enumerate(row):
                if c == "\0" or c in self.glyphs or c in self.advances:
                    continue
                cell = alpha[ri * ch:(ri + 1) * ch, ci * cw:(ci + 1) * cw]
                cols = np.nonzero(cell.any(axis=0))[0]
                width = int(cols.max()) + 1 if len(cols) else 0
                if scale != 1:
                    cell = _resize_nearest(cell, max(1, round(cw * scale)), height)
                self.glyphs[c] = (cell, int(width * scale + 0.5) + 1, 7 - ascent)

    def width(self, text):
        w = 0
        for c in text:
            if c in self.advances:
                w += self.advances[c]
            elif c in self.glyphs:
                w += self.glyphs[c][1]
            else:
                w += 6
        return w

    def draw(self, canvas, x, y, text, color, shadow=False, k=1):
        """canvas: uint8 (H,W,4) at GUI scale k; x,y in GUI px"""
        rgb = np.array([(color >> 16) & 255, (color >> 8) & 255, color & 255], np.float32)
        if shadow:
            self._draw(canvas, x + 1, y + 1, text, (rgb * 0.25).astype(np.uint8), k)
        self._draw(canvas, x, y, text, rgb.astype(np.uint8), k)

    def _draw(self, canvas, x, y, text, rgb, k):
        H, W = canvas.shape[:2]
        cx = x
        for c in text:
            if c in self.advances:
                cx += self.advances[c]
                continue
            g = self.glyphs.get(c)
            if g is None:
                cx += 6
                continue
            mask, adv, top = g
            m = np.repeat(np.repeat(mask, k, axis=0), k, axis=1)
            px, py = cx * k, (y + top) * k
            h, w = m.shape
            ox0, oy0 = max(0, -px), max(0, -py)
            ox1, oy1 = min(w, W - px), min(h, H - py)
            if ox1 > ox0 and oy1 > oy0:
                sub = m[oy0:oy1, ox0:ox1]
                region = canvas[py + oy0:py + oy1, px + ox0:px + ox1]
                region[sub, :3] = rgb
                region[sub, 3] = 255
            cx += adv


# ---------------------------------------------------------------- renderer

class Renderer:
    def __init__(self, jar_path):
        self.jar_path = jar_path
        self.zip = zipfile.ZipFile(jar_path)
        self._names = set(self.zip.namelist())
        self._jcache = {}
        self._tcache = {}
        self._mcache = {}
        self._icache = {}
        self._font = None
        self.fallbacks = {}        # id -> reason, for items drawn approximately/with fallback

    # ------------------------------------------------ assets
    def _read(self, path):
        if path not in self._names:
            return None
        return self.zip.read(path)

    def _json(self, path):
        if path in self._jcache:
            return self._jcache[path]
        b = self._read(path)
        j = None
        if b is not None:
            try:
                j = json.loads(b.decode("utf-8"))
            except ValueError as e:
                log.warning("bad json %s: %s", path, e)
        self._jcache[path] = j
        return j

    def _tex_path(self, path, first_frame=True):
        key = (path, first_frame)
        if key in self._tcache:
            return self._tcache[key]
        b = self._read(path)
        arr = None
        if b is not None:
            im = Image.open(io.BytesIO(b)).convert("RGBA")
            arr = np.asarray(im, dtype=np.float32) / 255.0
            if first_frame:
                meta = self._json(path + ".mcmeta")
                if meta and "animation" in meta:
                    an = meta["animation"]
                    H, W = arr.shape[:2]
                    fw = an.get("width", min(W, H))
                    fh = an.get("height", fw if "width" in an else min(W, H))
                    frames = an.get("frames")
                    idx = 0
                    if frames:
                        f0 = frames[0]
                        idx = f0.get("index", 0) if isinstance(f0, dict) else int(f0)
                    per_row = max(1, W // fw)
                    fx, fy = (idx % per_row) * fw, (idx // per_row) * fh
                    if fy + fh <= H and fx + fw <= W:
                        arr = arr[fy:fy + fh, fx:fx + fw]
            arr = np.ascontiguousarray(arr)
        self._tcache[key] = arr
        return arr

    def _tex(self, ref):
        """'minecraft:block/stone' -> texture array (first animation frame) or None"""
        if not ref:
            return None
        ref = _strip(ref)
        return self._tex_path(ASSETS + "textures/" + ref + ".png")

    def _missing_tex(self):
        a = np.zeros((16, 16, 4), np.float32)
        a[..., 3] = 1
        a[:8, :8, :3] = (0.97, 0.0, 0.97)
        a[8:, 8:, :3] = (0.97, 0.0, 0.97)
        return a

    def _is_translucent(self, tex):
        key = id(tex)
        a = tex[..., 3]
        return bool(((a > 0.1) & (a < 0.95)).any())

    # ------------------------------------------------ models
    def _model(self, ref, depth=0):
        key = _strip(ref)
        if key in self._mcache:
            return self._mcache[key]
        if key.startswith("builtin/"):
            m = {"id": key, "textures": {}, "elements": None, "display": {}, "gui_light": None,
                 "generated": key == "builtin/generated"}
            self._mcache[key] = m
            return m
        j = self._json(ASSETS + "models/" + key + ".json")
        if j is None:
            raise KeyError("model not found: " + key)
        base = {"textures": {}, "elements": None, "display": {}, "gui_light": None, "generated": False}
        if j.get("parent") and depth < 32:
            base = self._model(j["parent"], depth + 1)
        m = {
            "id": key,
            "textures": dict(base["textures"], **j.get("textures", {})),
            "elements": j["elements"] if "elements" in j else base["elements"],
            "display": dict(base["display"], **j.get("display", {})),
            "gui_light": j.get("gui_light", base["gui_light"]),
            "generated": base["generated"],
        }
        self._mcache[key] = m
        return m

    @staticmethod
    def _resolve(textures, ref):
        seen = 0
        while isinstance(ref, str) and ref.startswith("#") and seen < 16:
            ref = textures.get(ref[1:])
            seen += 1
        if isinstance(ref, dict):          # {"sprite": ..., "force_translucent": ..}
            ref = ref.get("sprite")
        if isinstance(ref, str) and ref.startswith("#"):
            return None
        return ref

    def _model_tex(self, model, ref, item_id):
        r = self._resolve(model["textures"], ref)
        t = self._tex(r) if r else None
        if t is None:
            log.warning("%s: missing texture %s (%s)", item_id, ref, r)
            self.fallbacks.setdefault(item_id, "missing texture %s" % r)
            t = self._missing_tex()
        return t

    def _model_quads(self, model, tints, item_id):
        quads = []
        for e in model["elements"] or []:
            f = [float(v) for v in e["from"]]
            t = [float(v) for v in e["to"]]
            rot = e.get("rotation")
            R = None
            if rot:
                o = np.array(rot.get("origin", [8, 8, 8]), float)
                if "axis" in rot:
                    ang = math.radians(float(rot.get("angle", 0)))
                    ax = rot["axis"]
                    R = {"x": _rx, "y": _ry, "z": _rz}[ax](ang)[:3, :3]
                    if rot.get("rescale") and abs(ang) > 1e-6:
                        s = 1.0 / math.cos(abs(ang))
                        sv = {"x": (1, s, s), "y": (s, 1, s), "z": (s, s, 1)}[ax]
                        R = np.diag(sv) @ R
                else:
                    R = (_rx(math.radians(rot.get("x", 0))) @ _ry(math.radians(rot.get("y", 0)))
                         @ _rz(math.radians(rot.get("z", 0))))[:3, :3]
            for d, face in e.get("faces", {}).items():
                if d not in _FACE_VERTS:
                    continue
                tex = self._model_tex(model, face.get("texture"), item_id)
                uv = face.get("uv") or _default_uv(d, f, t)
                H, W = tex.shape[:2]
                u1, v1, u2, v2 = uv[0] * W / 16, uv[1] * H / 16, uv[2] * W / 16, uv[3] * H / 16
                corners = [(u1, v1), (u1, v2), (u2, v2), (u2, v1)]
                sh = (int(face.get("rotation", 0)) // 90) % 4
                uvs = [corners[(i + sh) % 4] for i in range(4)]
                pos = np.array(_FACE_VERTS[d](f, t), float)
                normal = np.array(_FACE_NORMAL[d], float)
                if R is not None:
                    pos = (pos - o) @ R.T + o
                    normal = np.linalg.inv(R).T @ normal
                ti = face.get("tintindex", -1)
                tint = tints[ti] if (isinstance(ti, int) and 0 <= ti < len(tints)) else None
                quads.append(_Quad(pos / 16.0, uvs, tex, tint, normal, self._is_translucent(tex)))
        return quads

    # ------------------------------------------------ item definition walk
    def _collect(self, node, xf, out):
        if not isinstance(node, dict):
            return
        if "transformation" in node:
            xf = xf @ _transformation(node["transformation"])
        t = _strip(node.get("type", ""))
        if t == "model":
            out.append(("model", node["model"], node.get("tints", []), xf))
        elif t == "special":
            out.append(("special", node.get("model", {}), node.get("base"), xf))
        elif t == "composite":
            for m in node.get("models", []):
                self._collect(m, xf, out)
        elif t == "condition":
            self._collect(node.get("on_false"), xf, out)
        elif t == "select":
            prop = _strip(node.get("property", ""))
            chosen = None
            if prop == "display_context":
                for c in node.get("cases", []):
                    w = c.get("when")
                    if w == "gui" or (isinstance(w, list) and "gui" in w):
                        chosen = c.get("model")
                        break
            if chosen is None:
                chosen = node.get("fallback")
            if chosen is None and node.get("cases"):
                chosen = node["cases"][0].get("model")
            self._collect(chosen, xf, out)
        elif t == "range_dispatch":
            chosen = node.get("fallback")
            if chosen is None and node.get("entries"):
                chosen = node["entries"][0].get("model")
            self._collect(chosen, xf, out)
        elif t in ("empty", "bundle/selected_item"):
            pass
        else:
            log.warning("unknown item model type %s", t)

    def _tint_color(self, src, override):
        t = _strip(src.get("type", ""))
        if t == "constant":
            return _rgb_f(src.get("value", -1))
        if t == "grass":
            return self._colormap("grass", float(src.get("temperature", 0.5)), float(src.get("downfall", 1.0)))
        if t in ("potion", "dye", "firework", "map_color", "team", "custom_model_data"):
            if override is not None:
                c = _rgb_f(override)
                if c is not None:
                    return c
            if "default" in src:
                return _rgb_f(src["default"])
            return _rgb_f(DEFAULT_POTION) if t == "potion" else None
        if "default" in src:
            return _rgb_f(src["default"])
        return None

    def _colormap(self, name, temp, down):
        tex = self._tex_path(ASSETS + "textures/colormap/%s.png" % name)
        if tex is None:
            return _rgb_f({"grass": 0x7CBD6B, "foliage": 0x48B518}.get(name, 0xFFFFFF))
        temp = min(max(temp, 0.0), 1.0)
        down = min(max(down, 0.0), 1.0) * temp
        x = int((1 - temp) * 255)
        y = int((1 - down) * 255)
        return tex[min(y, tex.shape[0] - 1), min(x, tex.shape[1] - 1), :3].copy()

    # ------------------------------------------------ icon
    def icon(self, item_id, enchanted=False, scale=2, tint=None):
        """RGBA PIL image, 16*scale square, like the in-game inventory icon."""
        iid = _strip(str(item_id)).strip()
        key = (iid, bool(enchanted), _rgb_int(tint), int(scale))
        img = self._icache.get(key)
        if img is None:
            try:
                arr = self._render_icon(iid, int(scale), tint)
            except Exception as e:
                log.warning("%s: render failed (%s), using fallback", iid, e)
                self.fallbacks[iid] = "render error: %s" % e
                arr = self._fallback_icon(iid, int(scale))
            if enchanted or iid in INTRINSIC_GLINT:
                arr = self._glint(arr, int(scale))
            img = Image.fromarray(np.clip(arr * 255 + 0.5, 0, 255).astype(np.uint8), "RGBA")
            self._icache[key] = img
        return img.copy()

    def _render_icon(self, iid, k, tint):
        S = 16 * k
        d = self._json(ASSETS + "items/%s.json" % iid)
        if d is None:
            log.warning("%s: no item definition, guessing", iid)
            self.fallbacks[iid] = "no item definition"
            return self._fallback_icon(iid, k)
        layers = []
        self._collect(d.get("model"), np.eye(4), layers)
        groups, flats = [], []
        for layer in layers:
            if layer[0] == "model":
                _, ref, tints, xf = layer
                model = self._model(ref)
                colors = [self._tint_color(t, tint) for t in tints]
                if model["elements"]:
                    lights = LIGHTS_FLAT if model["gui_light"] == "front" else LIGHTS_3D
                    M = _display_matrix(model["display"].get("gui")) @ xf
                    groups.append((self._model_quads(model, colors, iid), M, lights))
                elif model["generated"]:
                    flats.append(self._flat(model, colors, S, iid))
                else:
                    log.warning("%s: model %s has no elements, using particle cube", iid, ref)
                    self.fallbacks[iid] = "no elements in %s" % ref
                    groups.append(self._particle_cube(model, iid))
            else:
                _, spec, base_ref, xf = layer
                base = self._model(base_ref) if base_ref else self._model("block/block")
                lights = LIGHTS_FLAT if base["gui_light"] == "front" else LIGHTS_3D
                quads = self._special_quads(spec, iid)
                if quads is None:
                    stype = _strip(spec.get("type", "?"))
                    log.warning("%s: special model %s approximated with particle cube", iid, stype)
                    self.fallbacks[iid] = "special %s -> particle cube" % stype
                    groups.append(self._particle_cube(base, iid))
                else:
                    M = _display_matrix(base["display"].get("gui")) @ xf
                    groups.append((quads, M, lights))
        out = np.zeros((S, S, 4), np.float32)
        if groups:
            out = _rasterize(groups, S)
        for f in flats:
            out = _over(out, f)
        if out[..., 3].max() == 0:
            raise ValueError("rendered empty")
        return out

    def _flat(self, model, colors, S, iid):
        texs = []
        i = 0
        while "layer%d" % i in model["textures"]:
            texs.append((i, self._model_tex(model, "#layer%d" % i, iid)))
            i += 1
        if not texs:
            raise ValueError("generated model without layers")
        size = max(t.shape[1] for _, t in texs)
        acc = np.zeros((size, size, 4), np.float32)
        for i, t in texs:
            t = _resize_nearest(t, size, size)
            if i < len(colors) and colors[i] is not None:
                t = t.copy()
                t[..., :3] *= colors[i]
            acc = _over(acc, t)
        return _resize_nearest(acc, S, S)

    def _particle_cube(self, model, iid):
        ref = self._resolve(model.get("textures", {}), "#particle")
        tex = self._tex(ref) if ref else None
        if tex is None:
            tex = self._missing_tex()
        quads = []
        for d in _FACE_VERTS:
            pos = np.array(_FACE_VERTS[d]([0, 0, 0], [16, 16, 16]), float) / 16
            H, W = tex.shape[:2]
            uvs = [(0, 0), (0, H), (W, H), (W, 0)]
            quads.append(_Quad(pos, uvs, tex, None, _FACE_NORMAL[d]))
        block = self._model("block/block")
        return (quads, _display_matrix(block["display"].get("gui")), LIGHTS_3D)

    def _fallback_icon(self, iid, k):
        S = 16 * k
        tex = self._tex("item/" + iid)
        if tex is not None:
            return _resize_nearest(tex, S, S).astype(np.float32)
        tex = self._tex("block/" + iid)
        if tex is not None:
            return _rasterize([self._particle_cube({"textures": {"particle": "block/" + iid}}, iid)], S)
        return _resize_nearest(self._missing_tex(), S, S)

    # ------------------------------------------------ special models
    def _etex(self, path):
        t = self._tex_path(ASSETS + "textures/" + path + ".png")
        if t is None:
            raise KeyError("missing entity texture " + path)
        return t

    def _special_quads(self, spec, iid):
        t = _strip(spec.get("type", ""))
        if t == "shulker_box":
            name = _strip(spec.get("texture", "shulker"))
            tex = self._etex("entity/shulker/" + name)
            parts = [_part(_ebox(tex, 0, 0, -8, -16, -8, 16, 12, 16) +
                           _ebox(tex, 0, 28, -8, -8, -8, 16, 8, 16), offset=(0, 24, 0))]
            return _bake_parts(parts)
        if t == "chest":
            name = _strip(spec.get("texture", "normal"))
            tex = self._etex("entity/chest/" + name)
            parts = [_part(_ebox(tex, 0, 19, 1, 0, 1, 14, 10, 14)),
                     _part(_ebox(tex, 0, 0, 1, 0, 0, 14, 5, 14) + _ebox(tex, 0, 0, 7, -2, 14, 2, 4, 1),
                           offset=(0, 9, 1))]
            return _bake_parts(parts)
        if t == "head":
            return self._head(spec.get("kind", "skeleton"))
        if t == "player_head":
            return self._head("player")
        if t == "shield":
            tex = self._etex("entity/shield/shield_base_nopattern")
            return _bake_parts([_part(_ebox(tex, 0, 0, -6, -11, -2, 12, 22, 1) +
                                      _ebox(tex, 26, 0, -1, -3, -1, 2, 6, 6))])
        if t == "banner":
            color = _rgb_f(DYE_COLORS.get(_strip(spec.get("color", "white")), 0xFFFFFF))
            tex = self._etex("entity/banner/banner_base").copy()
            base = self._etex("entity/banner/base").copy()
            base[..., :3] *= color
            tex = _over(tex, base)
            flag = _part(_ebox(tex, 0, 0, -10, 0, -2, 20, 40, 1), offset=(0, -44, 0))
            body = _part(_ebox(tex, 44, 0, -1, -42, -1, 2, 42, 2) + _ebox(tex, 0, 42, -10, -44, -1, 20, 2, 2))
            return _bake_parts([flag, body])
        if t == "conduit":
            tex = self._etex("entity/conduit/base")
            return _bake_parts([_part(_ebox(tex, 0, 0, -3, -3, -3, 6, 6, 6))])
        if t == "decorated_pot":
            base = self._etex("entity/decorated_pot/decorated_pot_base")
            side = self._etex("entity/decorated_pot/decorated_pot_side")
            parts = [
                _part(_ebox(base, 0, 0, 4, 17, 4, 8, 3, 8, inflate=0.2) +
                      _ebox(base, 0, 5, 5, 20, 5, 6, 1, 6, inflate=-0.1),
                      offset=(0, 37, 16), rot=(math.pi, 0, 0)),
                _part(_ebox(base, -14, 13, 0, 0, 0, 14, 0, 14), offset=(1, 16, 1)),
                _part(_ebox(base, -14, 13, 0, 0, 0, 14, 0, 14), offset=(1, 0, 1)),
            ]
            plane = lambda: _ebox(side, 1, 0, 0, 0, 0, 14, 16, 0)
            parts += [
                _part(plane(), offset=(15, 16, 1), rot=(0, 0, math.pi)),
                _part(plane(), offset=(1, 16, 1), rot=(0, -math.pi / 2, math.pi)),
                _part(plane(), offset=(15, 16, 15), rot=(0, math.pi / 2, math.pi)),
                _part(plane(), offset=(1, 16, 15), rot=(math.pi, 0, 0)),
            ]
            return _bake_parts(parts)
        return None

    def _head(self, kind):
        kind = _strip(kind)
        if kind == "player":
            tex = self._etex("entity/player/wide/steve")
            return _bake_parts([_part(_ebox(tex, 0, 0, -4, -8, -4, 8, 8, 8) +
                                      _ebox(tex, 32, 0, -4, -8, -4, 8, 8, 8, inflate=0.25))])
        if kind in ("skeleton", "wither_skeleton", "creeper"):
            path = {"skeleton": "entity/skeleton/skeleton", "wither_skeleton": "entity/skeleton/wither_skeleton",
                    "creeper": "entity/creeper/creeper"}[kind]
            tex = self._etex(path)
            return _bake_parts([_part(_ebox(tex, 0, 0, -4, -8, -4, 8, 8, 8))])
        if kind == "zombie":
            tex = self._etex("entity/zombie/zombie")
            return _bake_parts([_part(_ebox(tex, 0, 0, -4, -8, -4, 8, 8, 8) +
                                      _ebox(tex, 32, 0, -4, -8, -4, 8, 8, 8, inflate=0.25))])
        if kind == "piglin":
            tex = self._etex("entity/piglin/piglin")
            head = _part(_ebox(tex, 0, 0, -5, -8, -4, 10, 8, 8) + _ebox(tex, 31, 1, -2, -4, -5, 4, 4, 1) +
                         _ebox(tex, 2, 4, 2, -2, -5, 1, 2, 1) + _ebox(tex, 2, 0, -3, -2, -5, 1, 2, 1))
            hm = head[0]
            le = _part(_ebox(tex, 51, 6, 0, 0, -2, 1, 5, 4), offset=(4.5, -6, 0), rot=(0, 0, -0.5235988), parent=hm)
            re_ = _part(_ebox(tex, 39, 6, -1, 0, -2, 1, 5, 4), offset=(-4.5, -6, 0), rot=(0, 0, 0.5235988), parent=hm)
            return _bake_parts([head, le, re_])
        if kind == "dragon":
            tex = self._etex("entity/enderdragon/dragon")
            hq = (_ebox(tex, 176, 44, -6, -1, -24, 12, 5, 16) + _ebox(tex, 112, 30, -8, -8, -10, 16, 16, 16) +
                  _ebox(tex, 0, 0, -5, -12, -4, 2, 4, 6, mirror=True) + _ebox(tex, 112, 0, -5, -3, -22, 2, 2, 4, mirror=True) +
                  _ebox(tex, 0, 0, 3, -12, -4, 2, 4, 6) + _ebox(tex, 112, 0, 3, -3, -22, 2, 2, 4))
            head = _part(hq, offset=(0, -7.986666, 0), scale=0.75)
            jaw = _part(_ebox(tex, 176, 65, -6, 0, -16, 12, 4, 16), offset=(0, 4, -8), parent=head[0])
            return _bake_parts([head, jaw])
        raise KeyError("unknown head kind " + kind)

    # ------------------------------------------------ glint
    def _glint(self, arr, k):
        g = self._tex_path(ASSETS + "textures/misc/enchanted_glint_item.png")
        if g is None:
            return arr
        S = arr.shape[0]
        gh, gw = g.shape[:2]
        ys, xs = np.mgrid[0:S, 0:S].astype(np.float64)
        gx, gy = (xs + 0.5) / k, (ys + 0.5) / k          # GUI px 0..16
        ang = math.radians(10.0)
        span = 2.0                                         # glint texels per GUI px
        u = (gx * math.cos(ang) - gy * math.sin(ang)) * span + 10.0
        v = (gx * math.sin(ang) + gy * math.cos(ang)) * span + 70.0
        u0, v0 = np.floor(u), np.floor(v)
        fu, fv = (u - u0)[..., None], (v - v0)[..., None]
        u0 = u0.astype(np.intp) % gw
        v0 = v0.astype(np.intp) % gh
        u1, v1 = (u0 + 1) % gw, (v0 + 1) % gh
        c = (g[v0, u0, :3] * (1 - fu) * (1 - fv) + g[v0, u1, :3] * fu * (1 - fv) +
             g[v1, u0, :3] * (1 - fu) * fv + g[v1, u1, :3] * fu * fv)
        out = arr.copy()
        mask = (arr[..., 3] > 0)[..., None]
        out[..., :3] = np.where(mask, np.minimum(1.0, arr[..., :3] + c * c * GLINT_STRENGTH), arr[..., :3])
        return out

    # ------------------------------------------------ GUI
    @property
    def font(self):
        if self._font is None:
            self._font = _Font(self)
        return self._font

    def _gui_tex(self):
        t = self._tex_path(ASSETS + "textures/gui/container/shulker_box.png", first_frame=False)
        if t is None:
            t = self._tex_path(ASSETS + "textures/gui/container/generic_54.png", first_frame=False)
        if t is None:
            raise KeyError("no container texture")
        return t

    def _draw_slots(self, canvas, slots, ox, oy, k):
        """items + counts for slot dicts, slot 0 at GUI px (ox, oy), 18px grid"""
        for s in slots or []:
            try:
                idx = int(s.get("s", -1))
                iid = s.get("id")
                if not iid or not (0 <= idx < 27):
                    continue
                x, y = ox + (idx % 9) * 18, oy + (idx // 9) * 18
                ic = np.asarray(self.icon(iid, bool(s.get("e")), k, s.get("tint")))
                region = canvas[y * k:y * k + 16 * k, x * k:x * k + 16 * k]
                a = ic[..., 3:4].astype(np.float32) / 255
                region[..., :3] = (ic[..., :3] * a + region[..., :3] * (1 - a)).astype(np.uint8)
                region[..., 3] = np.maximum(region[..., 3], ic[..., 3])
                c = int(s.get("c", 1) or 1)
                if c > 1:
                    txt = str(c)
                    self.font.draw(canvas, x + 17 - self.font.width(txt), y + 9, txt, 0xFFFFFF, True, k)
            except Exception as e:
                log.warning("slot %r: %s", s, e)

    def slot_grid(self, slots, scale=2):
        """just the 9x3 slot area (162x54 GUI px) with items, no panel/title"""
        k = int(scale)
        gui = self._gui_tex()
        slot = gui[17:35, 7:25]
        grid = np.tile(slot, (3, 9, 1))
        canvas = (np.clip(_resize_nearest(grid, 162 * k, 54 * k), 0, 1) * 255 + 0.5).astype(np.uint8)
        canvas = np.ascontiguousarray(canvas)
        self._draw_slots(canvas, slots, 1, 1, k)
        return Image.fromarray(canvas, "RGBA")

    def shulker_gui(self, slots, title="Shulker Box", color=None, scale=2, title_color=None, tint_gui=True):
        """top part of the shulker box screen (title + 27 slots), 176x78 GUI px * scale.
        color: dye name ('red', ...) -> panel tinted like the ShulkerBoxTooltip mod does;
        None (or tint_gui=False) -> vanilla gray."""
        k = int(scale)
        gui = self._gui_tex()
        panel = np.concatenate([gui[0:71, 0:176], gui[159:166, 0:176]], axis=0).copy()
        dye = _rgb_f(DYE_COLORS.get(color)) if isinstance(color, str) and color in DYE_COLORS else (
            _rgb_f(color) if (color is not None and not isinstance(color, str)) else None)
        if dye is not None and tint_gui:
            mult = 1.0 - 0.45 * (1.0 - dye)
            panel[..., :3] *= mult
        canvas = (np.clip(_resize_nearest(panel, 176 * k, 78 * k), 0, 1) * 255 + 0.5).astype(np.uint8)
        canvas = np.ascontiguousarray(canvas)
        if title:
            tc = _rgb_int(title_color)
            self.font.draw(canvas, 8, 6, str(title), TITLE_COLOR if tc is None else tc, False, k)
        self._draw_slots(canvas, slots, 8, 18, k)
        return Image.fromarray(canvas, "RGBA")


# ---------------------------------------------------------------- CLI

def _shulker_color(item_id):
    iid = _strip(item_id or "")
    if iid.endswith("_shulker_box"):
        c = iid[:-len("_shulker_box")]
        if c in DYE_COLORS:
            return c
    return None


def _cmd_icons(r, outdir, ids, scale):
    os.makedirs(outdir, exist_ok=True)
    for iid in ids:
        r.icon(iid, scale=scale).save(os.path.join(outdir, _strip(iid) + ".png"))


def _cmd_catalog(r, catalog_path, outdir, scale, vanilla_gui):
    with open(catalog_path, encoding="utf-8") as f:
        cat = json.load(f)
    items = cat.get("items", [])
    for sub in ("icons", "shots", "thumbs"):
        os.makedirs(os.path.join(outdir, sub), exist_ok=True)
    ids = set()
    for it in items:
        if it.get("id"):
            ids.add(_strip(it["id"]))
        for s in it.get("in") or []:
            if s.get("id"):
                ids.add(_strip(s["id"]))
    for iid in sorted(ids):
        r.icon(iid, enchanted=False, scale=scale).save(os.path.join(outdir, "icons", iid + ".png"))
    n = 0
    for it in items:
        if not it.get("in") or "i" not in it:
            continue
        slots = [{"s": s.get("s"), "id": s.get("id"), "c": s.get("c", 1), "e": bool(s.get("e")),
                  "tint": s.get("tint")} for s in it["in"]]
        name = it.get("n") or []
        if isinstance(name, str):
            title, tcolor = name, None
        else:
            title = "".join(str(seg[0]) for seg in name if seg)
            tcolor = name[0][1] if name and len(name[0]) > 1 else None
        if not title:
            title = "Shulker Box"
        color = None if vanilla_gui else _shulker_color(it.get("id"))
        r.shulker_gui(slots, title=title, color=color, scale=scale,
                      title_color=tcolor).save(os.path.join(outdir, "shots", "%s.png" % it["i"]))
        r.slot_grid(slots, scale=scale).save(os.path.join(outdir, "thumbs", "%s.png" % it["i"]))
        n += 1
    log.info("catalog: %d icons, %d shots", len(ids), n)


def main(argv=None):
    ap = argparse.ArgumentParser(description="render Minecraft item icons / shulker GUIs from a client jar")
    ap.add_argument("--jar", required=True, help="Minecraft client jar (26.x)")
    ap.add_argument("--scale", type=int, default=2, help="GUI scale (default 2 -> 32px icons)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("icons", help="OUTDIR/<id>.png for each id")
    p.add_argument("outdir")
    p.add_argument("ids", nargs="+")
    p = sub.add_parser("catalog", help="icons/ shots/ thumbs/ from site/catalog.json")
    p.add_argument("catalog")
    p.add_argument("outdir")
    p.add_argument("--vanilla-gui", action="store_true", help="don't tint shulker GUIs by box color")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING,
                        format="%(levelname)s %(message)s")
    r = Renderer(a.jar)
    if a.cmd == "icons":
        _cmd_icons(r, a.outdir, a.ids, a.scale)
    else:
        _cmd_catalog(r, a.catalog, a.outdir, a.scale, a.vanilla_gui)
    if r.fallbacks:
        log.info("approximated/fallback: %s", ", ".join(sorted(r.fallbacks)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
