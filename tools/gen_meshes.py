"""
Generates smooth, textured 3D meshes (.glb) for the game: tower stonework, nexus marble, trees,
rocks and every hero's weapon. Shapes are built from curved surfaces (turned profiles, rounded
boxes, swept tubes, lofted blades, noise-shaped blobs) with procedurally painted textures, so
they don't look like stacked Roblox parts.

Run:  python3 tools/gen_meshes.py         -> art/meshes/Mesh_*.glb (+ previews with tools/preview)

Each mesh is authored in the same axes as the part-built model it replaces (X right, Y up,
models face -Z), so the game can fit it onto the old pieces automatically
(see ModelBuilder.applyMeshes).
"""
import io
import json
import math
import os
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

OUT = os.path.join(os.path.dirname(__file__), "..", "art", "meshes")
TEX = 512
rng = np.random.default_rng(7)


# =============================================================================== noise
def value_noise(w, h, scale, octaves=4, seed=0):
    r = np.random.default_rng(seed)
    out = np.zeros((h, w))
    amp, total = 1.0, 0.0
    for o in range(octaves):
        cells = max(2, int(scale * (2 ** o)))
        grid = r.random((cells + 1, cells + 1))
        img = Image.fromarray((grid * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC)
        out += np.asarray(img, dtype=float) / 255 * amp
        total += amp
        amp *= 0.5
    return out / total


def noise3(p, seed=0, freq=1.0):
    """Cheap smooth 3D noise from summed sines (deterministic, good enough for shapes)."""
    r = np.random.default_rng(seed)
    v = np.zeros(len(p))
    for _ in range(6):
        d = r.normal(size=3)
        d /= np.linalg.norm(d)
        f = freq * r.uniform(0.7, 1.6)
        v += np.sin(p @ d * f + r.uniform(0, 6.28)) / 6
    return v


# =============================================================================== textures
class Atlas:
    """One texture per mesh, split into named horizontal bands that pieces map their UVs into."""

    def __init__(self, bands):
        self.img = Image.new("RGB", (TEX, TEX))
        self.rect = {}
        total = sum(h for _, h, _ in bands)
        y = 0
        for name, h, painter in bands:
            px = int(round(h / total * TEX))
            px = TEX - y if name == bands[-1][0] else px
            tile = painter(TEX, px)
            self.img.paste(tile, (0, y))
            self.rect[name] = (0.0, y / TEX, 1.0, (y + px) / TEX)
            y += px

    def uv(self, name, u, v):
        x0, y0, x1, y1 = self.rect[name]
        pad = 1.5 / TEX
        u = np.clip(u, 0, 1)
        v = np.clip(v, 0, 1)
        return np.stack([x0 + pad + u * (x1 - x0 - 2 * pad), y0 + pad + v * (y1 - y0 - 2 * pad)], axis=-1)

    def png(self):
        buf = io.BytesIO()
        self.img.save(buf, "PNG", optimize=True)
        return buf.getvalue()


def tint(arr, color):
    c = np.array(color, dtype=float)
    return Image.fromarray(np.clip(arr[..., None] * c, 0, 255).astype(np.uint8))


def paint_bricks(base, mortar=(70, 68, 66), rows=10, cols=14, seed=1):
    def painter(w, h):
        n = value_noise(w, h, 6, seed=seed)
        img = np.zeros((h, w, 3))
        r = np.random.default_rng(seed)
        rh = h / rows
        for row in range(rows):
            off = (row % 2) * 0.5
            y0, y1 = int(row * rh), int((row + 1) * rh)
            for col in range(-1, cols + 1):
                x0 = int((col + off) * w / cols)
                x1 = int((col + off + 1) * w / cols)
                shade = r.uniform(0.82, 1.12)
                xa, xb = max(0, x0), min(w, x1)
                if xa < xb:
                    img[y0:y1, xa:xb] = np.array(base) * shade
        img *= (0.85 + 0.3 * n)[..., None]
        # mortar lines
        for row in range(rows + 1):
            y = int(row * rh)
            img[max(0, y - 2):y + 2] = mortar
        for row in range(rows):
            off = (row % 2) * 0.5
            y0, y1 = int(row * rh), int((row + 1) * rh)
            for col in range(cols + 1):
                x = int((col + off) * w / cols) % w
                img[y0:y1, max(0, x - 2):x + 2] = mortar
        im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))
        return im
    return painter


def paint_marble(base=(226, 224, 230), vein=(150, 150, 168), seed=3):
    def painter(w, h):
        n = value_noise(w, h, 3, octaves=5, seed=seed)
        x = np.linspace(0, 1, w)[None, :] * 6 + n * 7
        veins = np.abs(np.sin(x * math.pi)) ** 0.25
        img = np.array(base)[None, None, :] * (0.93 + 0.07 * n[..., None])
        mix = (1 - veins)[..., None]
        img = img * (1 - mix * 0.8) + np.array(vein) * mix * 0.8
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return painter


def paint_metal(base, streak=0.12, seed=5, vertical=False):
    def painter(w, h):
        n = value_noise(w, h, 8, seed=seed)
        lines = np.random.default_rng(seed).random(w if not vertical else h)
        lines = np.repeat(lines[None, :], h, 0) if not vertical else np.repeat(lines[:, None], w, 1)
        shade = 0.88 + 0.16 * n + streak * (lines - 0.5)
        grad = np.linspace(1.12, 0.88, h)[:, None]
        return tint(shade * grad, base)
    return painter


def paint_wood(base=(132, 88, 50), seed=7):
    def painter(w, h):
        n = value_noise(w, h, 4, seed=seed)
        y = np.linspace(0, 1, h)[:, None]
        grain = np.sin((y * 40 + n * 6) * math.pi) * 0.5 + 0.5
        return tint(0.78 + 0.3 * grain * (0.6 + 0.4 * n), base)
    return painter


def paint_bark(base=(98, 66, 40), seed=9):
    def painter(w, h):
        n = value_noise(w, h, 5, seed=seed)
        x = np.linspace(0, 1, w)[None, :]
        streaks = np.abs(np.sin((x * 24 + n * 3) * math.pi)) ** 3
        return tint(0.7 + 0.25 * n + 0.25 * (1 - streaks), base)
    return painter


def paint_leaves(base=(62, 128, 58), seed=11):
    def painter(w, h):
        n = value_noise(w, h, 10, octaves=5, seed=seed)
        blot = value_noise(w, h, 22, octaves=2, seed=seed + 1)
        img = np.array(base)[None, None, :] * (0.7 + 0.45 * n[..., None])
        img[..., 1] += (blot - 0.5) * 40
        img[..., 0] += (n - 0.5) * 20
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return painter


def paint_leather(base=(90, 58, 34), seed=13):
    def painter(w, h):
        n = value_noise(w, h, 14, seed=seed)
        img = tint(0.75 + 0.35 * n, base)
        d = ImageDraw.Draw(img)
        for x in range(0, w, 24):  # wrap lines
            d.line([(x, 0), (x + 12, h)], fill=tuple(int(c * 0.6) for c in base), width=2)
        return img
    return painter


def paint_rock(base=(128, 126, 132), seed=17):
    def painter(w, h):
        n = value_noise(w, h, 6, octaves=5, seed=seed)
        speck = value_noise(w, h, 60, octaves=1, seed=seed + 1)
        img = np.array(base)[None, None, :] * (0.7 + 0.4 * n[..., None] + 0.08 * (speck[..., None] - 0.5))
        img[..., 1] += (value_noise(w, h, 3, seed=seed + 2) - 0.6).clip(0) * 60  # moss
        return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return painter


# =============================================================================== mesh building
class Mesh:
    def __init__(self):
        self.pos, self.uv, self.idx, self.flat = [], [], [], []
        self.n = 0

    def add(self, pos, uv, tris, flat=False):
        pos = np.asarray(pos, dtype=float).reshape(-1, 3)
        uv = np.asarray(uv, dtype=float).reshape(-1, 2)
        tris = np.asarray(tris, dtype=np.int64).reshape(-1, 3) + self.n
        self.pos.append(pos)
        self.uv.append(uv)
        self.idx.append(tris)
        self.flat.append(np.full(len(tris), flat))
        self.n += len(pos)
        return self

    def finalize(self):
        """Returns (positions, normals, uvs, indices); smooth normals except flat pieces."""
        P = np.concatenate(self.pos)
        U = np.concatenate(self.uv)
        T = np.concatenate(self.idx)
        F = np.concatenate(self.flat)
        smooth_t, flat_t = T[~F], T[F]
        N = np.zeros_like(P)
        if len(smooth_t):
            fn = np.cross(P[smooth_t[:, 1]] - P[smooth_t[:, 0]], P[smooth_t[:, 2]] - P[smooth_t[:, 0]])
            for k in range(3):
                np.add.at(N, smooth_t[:, k], fn)
        lens = np.linalg.norm(N, axis=1, keepdims=True)
        N = np.where(lens > 1e-9, N / np.maximum(lens, 1e-9), np.array([0, 1, 0]))
        outP, outN, outU, outT = [P], [N], [U], [smooth_t]
        if len(flat_t):
            fp = P[flat_t].reshape(-1, 3)
            fu = U[flat_t].reshape(-1, 2)
            fn = np.cross(P[flat_t[:, 1]] - P[flat_t[:, 0]], P[flat_t[:, 2]] - P[flat_t[:, 0]])
            fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-9)
            base = len(P)
            outP.append(fp)
            outN.append(np.repeat(fn, 3, axis=0))
            outU.append(fu)
            outT.append(np.arange(len(fp)).reshape(-1, 3) + base)
        return (np.concatenate(outP).astype(np.float32), np.concatenate(outN).astype(np.float32),
                np.concatenate(outU).astype(np.float32), np.concatenate(outT).astype(np.uint32))

    def tri_count(self):
        return sum(len(t) for t in self.idx)


def grid_tris(rows, cols, closed=True):
    """Triangles for a (rows+1) x (cols+1 or cols) vertex grid; columns wrap if closed."""
    tris = []
    w = cols + 1
    for i in range(rows):
        for j in range(cols):
            a, b = i * w + j, i * w + j + 1
            c, d = (i + 1) * w + j, (i + 1) * w + j + 1
            tris += [(a, c, b), (b, c, d)]
    return tris


def lathe(mesh, atlas, band, profile, seg=40, center=(0, 0, 0), radial=None, u_repeat=1.0, flat=False):
    """Surface of revolution around Y. profile: list of (radius, y). radial(theta, y) -> radius scale."""
    prof = np.array(profile, dtype=float)
    seglen = np.r_[0, np.cumsum(np.linalg.norm(np.diff(prof, axis=0), axis=1))]
    vparam = seglen / max(seglen[-1], 1e-9)
    th = np.linspace(0, 2 * math.pi, seg + 1)
    P, UV = [], []
    for (r, y), v in zip(prof, vparam):
        rr = r * (radial(th, y) if radial else 1.0)
        P.append(np.stack([center[0] + rr * np.cos(th), np.full_like(th, center[1] + y), center[2] + rr * np.sin(th)], -1))
        UV.append(atlas.uv(band, (th / (2 * math.pi) * u_repeat) % 1.0001, np.full_like(th, v)))
    P = np.concatenate(P)
    UV = np.concatenate(UV)
    tris = grid_tris(len(prof) - 1, seg)  # outward-facing when the profile runs upward
    mesh.add(P, UV, tris, flat=flat)
    for k, (r, y) in ((0, prof[0]), (-1, prof[-1])):
        if r > 1e-6:  # cap
            ring = np.stack([center[0] + r * np.cos(th[:-1]), np.full(seg, center[1] + y), center[2] + r * np.sin(th[:-1])], -1)
            cp = np.vstack([[center[0], center[1] + y, center[2]], ring])
            cuv = atlas.uv(band, np.r_[0.5, 0.5 + 0.5 * np.cos(th[:-1])], np.r_[0.5, 0.5 + 0.5 * np.sin(th[:-1])])
            t = [(0, i + 1, (i + 1) % seg + 1) for i in range(seg)]
            if k == 0:
                t = [(a, c, b) for a, b, c in t]
            mesh.add(cp, cuv, [(a, c, b) for a, b, c in t], flat=True)


def rounded_box(mesh, atlas, band, size, center, bevel=0.15, n=6, rot=None):
    hx, hy, hz = np.array(size) / 2
    inner = np.array([hx - bevel, hy - bevel, hz - bevel]).clip(0)
    faces = [(0, 1), (0, -1), (1, 1), (1, -1), (2, 1), (2, -1)]
    for axis, sign in faces:
        a1, a2 = [i for i in range(3) if i != axis]
        s = np.linspace(-1, 1, n + 1)
        g1, g2 = np.meshgrid(s, s, indexing="ij")
        p = np.zeros((n + 1, n + 1, 3))
        p[..., axis] = sign
        p[..., a1] = g1
        p[..., a2] = g2
        p = p.reshape(-1, 3) * np.array([hx, hy, hz])
        q = np.clip(p, -inner, inner)
        d = p - q
        d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
        p = q + d * bevel
        if rot is not None:
            p = p @ rot.T
        p += center
        uv = atlas.uv(band, (g1.ravel() + 1) / 2, (g2.ravel() + 1) / 2)
        tris = grid_tris(n, n)
        natural = -1 if axis == 1 else 1  # grid normal is +X, -Y, +Z for the three axes
        if natural != sign:
            tris = [(a, c, b) for a, b, c in tris]
        mesh.add(p, uv, tris)


def tube(mesh, atlas, band, path, radius, sides=12, u_repeat=1.0):
    """Swept tube along a polyline; radius is a number or a function of t in [0, 1]."""
    path = np.asarray(path, dtype=float)
    n = len(path)
    tang = np.gradient(path, axis=0)
    tang /= np.linalg.norm(tang, axis=1, keepdims=True)
    ref = np.array([0, 0, 1.0]) if abs(tang[0][2]) < 0.9 else np.array([1.0, 0, 0])
    normal = np.cross(tang[0], ref)
    normal /= np.linalg.norm(normal)
    th = np.linspace(0, 2 * math.pi, sides + 1)
    P, UV = [], []
    for i in range(n):
        if i > 0:  # parallel transport
            normal = normal - tang[i] * normal.dot(tang[i])
            normal /= np.linalg.norm(normal)
        binorm = np.cross(tang[i], normal)
        t = i / (n - 1)
        r = radius(t) if callable(radius) else radius
        ring = path[i] + r * (np.outer(np.cos(th), normal) + np.outer(np.sin(th), binorm))
        P.append(ring)
        UV.append(atlas.uv(band, th / (2 * math.pi), np.full_like(th, (t * u_repeat) % 1.0)))
    mesh.add(np.concatenate(P), np.concatenate(UV), [(a, c, b) for a, b, c in grid_tris(n - 1, sides)])


def loft(mesh, atlas, band, sections, flat=True):
    """Connects closed 2D cross-sections (counter-clockwise points) ordered toward -Z."""
    m = len(sections[0][1])
    P, UV = [], []
    for k, (z, pts) in enumerate(sections):
        for j, (x, y) in enumerate(list(pts) + [pts[0]]):
            P.append((x, y, z))
            UV.append((j / m, k / (len(sections) - 1)))
    P = np.array(P)
    UV = atlas.uv(band, np.array(UV)[:, 0], np.array(UV)[:, 1])
    mesh.add(P, UV, grid_tris(len(sections) - 1, m), flat=flat)


def icosphere(subdiv=3):
    t = (1 + 5 ** 0.5) / 2
    v = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
         (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    f = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6),
         (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    verts = [np.array(p, dtype=float) / np.linalg.norm(p) for p in v]
    cache = {}

    def mid(a, b):
        key = (min(a, b), max(a, b))
        if key not in cache:
            m = verts[a] + verts[b]
            verts.append(m / np.linalg.norm(m))
            cache[key] = len(verts) - 1
        return cache[key]

    for _ in range(subdiv):
        nf = []
        for a, b, c in f:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            nf += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        f = nf
    return np.array(verts), np.array(f)


def blob(mesh, atlas, band, center, radius, squash=(1, 1, 1), bumps=0.18, freq=2.2, seed=0, subdiv=3, flat=False):
    v, f = icosphere(subdiv)
    d = 1 + bumps * noise3(v * 1.0, seed=seed, freq=freq)
    p = v * d[:, None] * radius * np.array(squash) + center
    uv = atlas.uv(band, 0.5 + np.arctan2(v[:, 2], v[:, 0]) / (2 * math.pi), 0.5 - np.arcsin(np.clip(v[:, 1], -1, 1)) / math.pi)
    mesh.add(p, uv, f, flat=flat)


def rot_y(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])


def rot_x(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]])


def rot_z(a):
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])


def add_rotated(mesh, build, mat=None, offset=(0, 0, 0)):
    tmp = Mesh()
    build(tmp)
    start = 0
    for p, u, t, fl in zip(tmp.pos, tmp.uv, tmp.idx, tmp.flat):
        q = p @ mat.T if mat is not None else p
        mesh.add(q + np.array(offset), u, t - start, flat=bool(fl[0]) if len(fl) else False)
        start += len(p)


# =============================================================================== models
def tower():
    atlas = Atlas([
        ("wall", 5, paint_bricks((150, 148, 156), rows=14, cols=18, seed=21)),
        ("base", 2, paint_bricks((112, 110, 120), rows=4, cols=10, seed=22)),
        ("trim", 1, paint_metal((178, 176, 184), streak=0.05, seed=23)),
        ("merlon", 1, paint_bricks((168, 166, 172), rows=3, cols=4, seed=24)),
    ])
    m = Mesh()
    lathe(m, atlas, "base", [(0, 0), (4.95, 0), (5.0, 0.1), (5.0, 1.3), (4.85, 1.5), (4.0, 1.5), (4.0, 2.4), (3.85, 2.55), (0, 2.55)], seg=56)
    taper = [(3.05 - 0.15 * (y - 2.5) / 10.5, y) for y in np.linspace(2.5, 13.0, 12)]
    lathe(m, atlas, "wall", [(0, 2.5)] + taper + [(0, 13.0)], seg=56, u_repeat=3)
    for y in (3.9, 10.4):
        lathe(m, atlas, "trim", [(0, y - 0.32), (3.15, y - 0.32), (3.25, y - 0.2), (3.25, y + 0.2), (3.15, y + 0.32), (0, y + 0.32)], seg=56)
    lathe(m, atlas, "base", [(0, 12.4), (2.95, 12.4), (3.6, 13.2), (4.1, 13.25), (4.15, 13.95), (4.05, 14.05), (0, 14.05)], seg=56)
    for i in range(8):
        a = math.radians(i * 45 + 22.5)
        c = np.array([3.5 * math.sin(a), 14.75, 3.5 * math.cos(a)])
        rounded_box(m, atlas, "merlon", (1.35, 1.5, 1.1), c, bevel=0.28, n=5, rot=rot_y(a))
    return {"TowerStone": (m, atlas)}


def nexus():
    atlas = Atlas([
        ("marble", 5, paint_marble(seed=31)),
        ("marble2", 2, paint_marble((206, 206, 216), (140, 140, 160), seed=32)),
        ("gold", 1, paint_metal((228, 182, 72), streak=0.2, seed=33)),
    ])
    m = Mesh()
    lathe(m, atlas, "marble2", [(0, 0), (8.45, 0), (8.5, 0.1), (8.5, 1.3), (8.3, 1.5), (0, 1.5)], seg=72)
    lathe(m, atlas, "marble", [(0, 1.5), (6.75, 1.5), (6.75, 2.5), (6.55, 2.7), (0, 2.7)], seg=72)
    lathe(m, atlas, "marble2", [(0, 2.7), (5.0, 2.7), (5.0, 3.55), (4.85, 3.7), (0, 3.7)], seg=72)
    # pedestal: a turned gold chalice under the crystal
    lathe(m, atlas, "gold", [(0, 3.7), (1.6, 3.7), (1.6, 3.9), (1.0, 4.2), (0.7, 4.8), (0.9, 5.2), (1.25, 5.5), (1.2, 5.7), (0, 5.7)], seg=40)
    # fluted pillars with turned base and capital
    flutes = lambda th, y: 1 + 0.06 * np.cos(th * 12)
    for i in range(4):
        a = math.radians(45 + i * 90)
        c = (6.9 * math.sin(a), 0, 6.9 * math.cos(a))
        lathe(m, atlas, "marble2", [(0, 1.5), (0.9, 1.5), (0.9, 1.75), (0.75, 1.9), (0, 1.9)], seg=28, center=c)
        lathe(m, atlas, "marble", [(0, 1.9)] + [(0.62, y) for y in np.linspace(1.9, 7.3, 8)] + [(0, 7.3)], seg=36, center=c, radial=flutes)
        lathe(m, atlas, "gold", [(0, 7.3), (0.7, 7.3), (0.9, 7.55), (0.9, 7.85), (0.75, 7.95), (0, 7.95)], seg=28, center=c)
    return {"NexusMarble": (m, atlas)}


def tree():
    atlas = Atlas([
        ("bark", 2, paint_bark(seed=41)),
        ("leaves", 3, paint_leaves(seed=42)),
        ("leaves2", 2, paint_leaves((74, 142, 64), seed=43)),
    ])
    m = Mesh()
    wobble = lambda th, y: 1 + 0.08 * np.sin(th * 5 + y * 1.3) + (0.35 * np.exp(-y * 2.2)) * (0.5 + 0.5 * np.cos(th * 4))
    lathe(m, atlas, "bark", [(0, 0)] + [(0.85 - 0.18 * (y / 5.6), y) for y in np.linspace(0, 5.6, 10)] + [(0, 5.6)], seg=24, radial=wobble)
    tube(m, atlas, "bark", [(0.3, 4.4, 0), (0.9, 5.1, 0.1), (1.5, 5.8, 0.2), (1.9, 6.3, 0.3)], lambda t: 0.32 - 0.18 * t, sides=10)
    tube(m, atlas, "bark", [(-0.2, 4.8, 0), (-0.8, 5.6, -0.2), (-1.3, 6.4, -0.4)], lambda t: 0.28 - 0.16 * t, sides=10)
    leaves = [(3.1, (0, 6.4, 0)), (2.3, (1.9, 6.0, 1.0)), (2.1, (-1.6, 7.2, -0.9)), (2.0, (-1.2, 5.8, 1.6)), (1.9, (1.4, 7.6, -1.2)), (1.7, (0.2, 9.0, 0.3))]
    for i, (r, c) in enumerate(leaves):
        blob(m, atlas, "leaves" if i % 2 == 0 else "leaves2", np.array(c), r, squash=(1, 0.88, 1), bumps=0.14, freq=2.6, seed=50 + i)
    return {"Tree": (m, atlas)}


def rock():
    atlas = Atlas([("rock", 1, paint_rock(seed=61))])
    m = Mesh()
    for i, (r, c, sq) in enumerate([(1.6, (0, 1.0, 0), (1.2, 0.8, 1.0)), (1.0, (1.7, 0.6, 0.5), (1.0, 0.75, 1.1)), (0.7, (-1.3, 0.45, 0.8), (1.1, 0.7, 0.9))]):
        blob(m, atlas, "rock", np.array(c), r, squash=sq, bumps=0.22, freq=1.8, seed=70 + i, subdiv=2, flat=True)
    return {"Rock": (m, atlas)}


# ------------------------------------------------------------------------------ weapons
def blade_section(w, t, edge=0.25):
    """Lens-shaped blade cross-section (sharp edges, thicker spine)."""
    return [(w, 0), (w * edge, t), (-w * edge, t), (-w, 0), (-w * edge, -t), (w * edge, -t)]


def sword():
    atlas = Atlas([
        ("steel", 3, paint_metal((215, 220, 232), streak=0.25, seed=81)),
        ("gold", 1, paint_metal((226, 180, 70), streak=0.2, seed=82)),
        ("grip", 1, paint_leather(seed=83)),
    ])
    m = Mesh()
    secs = []
    for k, z in enumerate(np.linspace(-1.0, -4.15, 10)):
        f = k / 9
        secs.append((z, blade_section(0.17 * (1 - 0.18 * f), 0.05 * (1 - 0.3 * f))))
    secs.append((-4.65, blade_section(0.005, 0.004)))
    loft(m, atlas, "steel", secs)
    # curved crossguard with rounded ends
    guard = [(x, 0.08 - 0.12 * (x / 0.55) ** 2, -0.92) for x in np.linspace(-0.55, 0.55, 9)]
    tube(m, atlas, "gold", guard, lambda t: 0.1 + 0.05 * abs(t - 0.5) * 2, sides=10)
    for x in (-0.58, 0.58):
        blob(m, atlas, "gold", np.array([x, 0.08 - 0.12, -0.92]), 0.13, bumps=0, seed=1, subdiv=2)
    # wrapped grip and pommel
    add_rotated(m, lambda mm: lathe(mm, atlas, "grip", [(0, 0)] + [(0.12 + 0.015 * math.sin(y * 50), y) for y in np.linspace(0, 0.8, 16)] + [(0, 0.8)], seg=16), rot_x(math.pi / 2), (0, 0, -0.85))
    blob(m, atlas, "gold", np.array([0, 0, 0.02]), 0.19, squash=(1, 1, 0.85), bumps=0, subdiv=2)
    return {"Sword": (m, atlas)}


def dagger():
    atlas = Atlas([
        ("steel", 3, paint_metal((215, 220, 232), streak=0.25, seed=91)),
        ("dark", 1, paint_metal((70, 72, 82), streak=0.1, seed=92)),
        ("grip", 1, paint_leather((50, 40, 34), seed=93)),
    ])
    m = Mesh()
    secs = [(z, blade_section(0.12 - 0.03 * k / 6, 0.035)) for k, z in enumerate(np.linspace(-0.75, -2.05, 7))]
    secs.append((-2.5, blade_section(0.004, 0.003)))
    loft(m, atlas, "steel", secs)
    tube(m, atlas, "dark", [(x, 0, -0.7) for x in np.linspace(-0.27, 0.27, 6)], 0.07, sides=8)
    add_rotated(m, lambda mm: lathe(mm, atlas, "grip", [(0, 0)] + [(0.1 + 0.012 * math.sin(y * 45), y) for y in np.linspace(0, 0.62, 12)] + [(0, 0.62)], seg=14), rot_x(math.pi / 2), (0, 0, -0.67))
    blob(m, atlas, "dark", np.array([0, 0, -0.02]), 0.11, bumps=0, subdiv=2)
    return {"Dagger": (m, atlas)}


def staff():
    atlas = Atlas([
        ("wood", 3, paint_wood(seed=101)),
        ("gold", 1, paint_metal((228, 182, 72), streak=0.2, seed=102)),
    ])
    m = Mesh()
    gnarl = lambda th, y: 1 + 0.12 * np.sin(y * 3.1) * np.cos(th * 2) + 0.06 * np.sin(y * 7)
    lathe(m, atlas, "wood", [(0, -0.1)] + [(0.13 + 0.02 * math.sin(y * 2), y) for y in np.linspace(-0.1, 5.0, 18)] + [(0.17, 5.05), (0, 5.1)], seg=14, radial=gnarl)
    lathe(m, atlas, "gold", [(0, 4.9), (0.2, 4.9), (0.24, 5.05), (0.2, 5.2), (0, 5.2)], seg=16)
    # gold ring around the orb and four curling claws holding it
    ring = [(0.52 * math.cos(a), 5.45, 0.52 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 33)]
    tube(m, atlas, "gold", ring, 0.05, sides=8)
    for k in range(4):
        a = k * math.pi / 2 + math.pi / 4
        path = []
        for t in np.linspace(0, 1, 9):
            r = 0.18 + 0.38 * math.sin(t * math.pi * 0.9)
            path.append((r * math.cos(a), 5.15 + t * 0.85, r * math.sin(a)))
        tube(m, atlas, "gold", path, lambda t: 0.07 * (1 - 0.7 * t), sides=8)
    return {"Staff": (m, atlas)}


def bow():
    atlas = Atlas([
        ("wood", 3, paint_wood((120, 78, 44), seed=111)),
        ("grip", 1, paint_leather(seed=112)),
        ("string", 1, paint_metal((235, 230, 220), streak=0.02, seed=113)),
    ])
    m = Mesh()
    # recurve limbs: arcs toward the archer (+Z) with tips flicking forward
    def limb(sign):
        pts = []
        for t in np.linspace(0, 1, 16):
            y = 2.2 + sign * (0.35 + t * 1.85)
            z = -0.7 + 0.62 * math.sin(t * math.pi * 0.62) - 0.22 * max(0, t - 0.82) / 0.18
            pts.append((0, y, z))
        return pts
    for sign in (1, -1):
        tube(m, atlas, "wood", limb(sign), lambda t: 0.1 - 0.055 * t, sides=10)
    tube(m, atlas, "grip", [(0, y, -0.7) for y in np.linspace(1.75, 2.65, 5)], 0.13, sides=12)
    top, bottom = limb(1)[-1], limb(-1)[-1]
    tube(m, atlas, "string", [bottom, (0, 2.2, -0.12), top], 0.018, sides=5)
    return {"Bow": (m, atlas)}


def hammer():
    atlas = Atlas([
        ("steel", 2, paint_metal((92, 96, 108), streak=0.18, seed=121)),
        ("gold", 1, paint_metal((222, 176, 70), streak=0.2, seed=122)),
        ("wood", 2, paint_wood((110, 74, 42), seed=123)),
        ("grip", 1, paint_leather(seed=124)),
    ])
    m = Mesh()
    lathe(m, atlas, "wood", [(0, 0.6), (0.16, 0.6)] + [(0.16, y) for y in np.linspace(0.6, 3.7, 6)] + [(0, 3.7)], seg=14)
    lathe(m, atlas, "grip", [(0, 0.7)] + [(0.19 + 0.02 * math.sin(y * 30), y) for y in np.linspace(0.7, 1.9, 14)] + [(0, 1.9)], seg=14)
    blob(m, atlas, "gold", np.array([0, 0.62, 0]), 0.22, bumps=0, subdiv=2)
    # barrel-shaped head along Z with bevelled faces and gold bands
    head = [(0, -0.9), (0.42, -0.9), (0.5, -0.82), (0.55, -0.5), (0.56, 0), (0.55, 0.5), (0.5, 0.82), (0.42, 0.9), (0, 0.9)]
    add_rotated(m, lambda mm: lathe(mm, atlas, "steel", head, seg=28), rot_x(math.pi / 2), (0, 4.1, 0))
    for zc in (-0.55, 0.55):
        add_rotated(m, lambda mm: lathe(mm, atlas, "gold", [(0, -0.09), (0.6, -0.09), (0.6, 0.09), (0, 0.09)], seg=28), rot_x(math.pi / 2), (0, 4.1, zc))
    return {"Hammer": (m, atlas)}


def rifle():
    atlas = Atlas([
        ("metal", 2, paint_metal((70, 72, 82), streak=0.2, seed=131)),
        ("wood", 2, paint_wood((128, 84, 46), seed=132)),
        ("brass", 1, paint_metal((214, 168, 70), streak=0.15, seed=133)),
    ])
    m = Mesh()
    # stock: lofted profile that thickens toward the butt
    secs = []
    for k, z in enumerate(np.linspace(-0.45, 0.65, 6)):
        f = k / 5
        hh = 0.2 + 0.2 * f
        w = 0.14 + 0.03 * f
        y0 = 2.2 - 0.18 * f
        secs.append((z, [(w, y0 + hh), (-w, y0 + hh), (-w, y0 - hh), (w, y0 - hh)]))
    loft(m, atlas, "wood", secs[::-1], flat=False)
    rounded_box(m, atlas, "metal", (0.36, 0.5, 1.35), np.array([0, 2.25, -0.95]), bevel=0.08, n=4)
    add_rotated(m, lambda mm: lathe(mm, atlas, "metal", [(0, 0), (0.13, 0), (0.13, 2.4), (0.15, 2.42), (0.15, 2.55), (0.09, 2.58), (0, 2.58)], seg=18), rot_x(-math.pi / 2), (0, 2.36, -1.55))
    add_rotated(m, lambda mm: lathe(mm, atlas, "metal", [(0, 0), (0.09, 0), (0.09, 1.9), (0, 1.9)], seg=14), rot_x(-math.pi / 2), (0, 2.12, -1.6))
    add_rotated(m, lambda mm: lathe(mm, atlas, "metal", [(0, 0), (0.17, 0), (0.12, 0.15), (0.12, 0.75), (0.17, 0.9), (0, 0.9)], seg=18), rot_x(-math.pi / 2), (0, 2.66, -0.6))
    tube(m, atlas, "metal", [(0, 1.98, -0.45), (0, 1.75, -0.55), (0, 1.72, -0.85), (0, 1.95, -1.0)], 0.04, sides=8)
    add_rotated(m, lambda mm: lathe(mm, atlas, "brass", [(0, 0), (0.16, 0), (0.16, 0.18), (0, 0.18)], seg=18), rot_x(-math.pi / 2), (0, 2.36, -4.05))
    return {"Rifle": (m, atlas)}


# =============================================================================== glTF writer
def write_glb(path, name, mesh, atlas, metallic=0.0, roughness=0.8):
    P, N, U, I = mesh.finalize()
    tex = atlas.png()
    blobs, views = [], []
    offset = 0

    def add_view(data, target=None):
        nonlocal offset
        pad = (-len(data)) % 4
        blobs.append(data + b"\0" * pad)
        v = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if target:
            v["target"] = target
        views.append(v)
        offset += len(data) + pad
        return len(views) - 1

    vp = add_view(P.tobytes(), 34962)
    vn = add_view(N.tobytes(), 34962)
    vu = add_view(U.tobytes(), 34962)
    vi = add_view(I.tobytes(), 34963)
    vt = add_view(tex)
    gltf = {
        "asset": {"version": "2.0", "generator": "Roblox MOBA gen_meshes.py"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": name, "mesh": 0}],
        "meshes": [{"name": name, "primitives": [{"attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}, "indices": 3, "material": 0}]}],
        "materials": [{"name": name, "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}, "metallicFactor": metallic, "roughnessFactor": roughness}}],
        "textures": [{"source": 0, "sampler": 0}],
        "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071}],
        "images": [{"bufferView": vt, "mimeType": "image/png", "name": name}],
        "accessors": [
            {"bufferView": vp, "componentType": 5126, "count": len(P), "type": "VEC3", "min": P.min(0).tolist(), "max": P.max(0).tolist()},
            {"bufferView": vn, "componentType": 5126, "count": len(N), "type": "VEC3"},
            {"bufferView": vu, "componentType": 5126, "count": len(U), "type": "VEC2"},
            {"bufferView": vi, "componentType": 5125, "count": int(I.size), "type": "SCALAR"},
        ],
        "bufferViews": views,
        "buffers": [{"byteLength": offset}],
    }
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    binary = b"".join(blobs)
    total = 12 + 8 + len(js) + 8 + len(binary)
    with open(path, "wb") as f:
        f.write(struct.pack("<III", 0x46546C67, 2, total))
        f.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
        f.write(struct.pack("<II", len(binary), 0x004E4942) + binary)
    return len(I) // 3, P.min(0), P.max(0)


MATERIAL = {  # metallic, roughness
    "TowerStone": (0.0, 0.9), "NexusMarble": (0.05, 0.45), "Tree": (0.0, 0.95), "Rock": (0.0, 0.95),
    "Sword": (0.6, 0.35), "Dagger": (0.6, 0.35), "Staff": (0.1, 0.7), "Bow": (0.0, 0.75),
    "Hammer": (0.55, 0.4), "Rifle": (0.4, 0.5),
}

if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for builder in (tower, nexus, tree, rock, sword, dagger, staff, bow, hammer, rifle):
        for name, (mesh, atlas) in builder().items():
            met, rough = MATERIAL[name]
            path = os.path.join(OUT, "Mesh_%s.glb" % name)
            tris, lo, hi = write_glb(path, "Mesh_" + name, mesh, atlas, met, rough)
            print("Mesh_%-12s %6d triangles  size %s  %d KB" % (name, tris, np.round(hi - lo, 2), os.path.getsize(path) // 1024))
