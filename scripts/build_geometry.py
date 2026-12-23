#!/usr/bin/env python3
"""Build data/geometry.json from the real BodyParts3D meshes.

Every shape on the site (bones, muscles, joint surfaces, ligaments, meridians,
nerves, skin outline) is derived here from the BodyParts3D STL files listed in
scripts/models_manifest.json.

    python scripts/build_geometry.py

The STL files (about 470 MB, including the FMA7163 skin mesh) are only needed to
build, and live in source_models/, which is not in git.
"""
import argparse
import itertools
import json
from pathlib import Path

import fast_simplification
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "source_models"  # BodyParts3D STL files, not in git
MANIFEST = ROOT / "scripts" / "models_manifest.json"
TARGET_HEIGHT, CENTER_Y = 1.95, 0.62


# ── Mesh helpers ─────────────────────────────────────────────────────────────
def read_stl(path):
    rec = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    return np.fromfile(path, dtype=rec, offset=84)["v"].astype(np.float32)  # (T,3,3)


def weld(tris, cell):
    """Vertex-clustering decimation: returns (verts, faces)."""
    pts = tris.reshape(-1, 3)
    _, inv = np.unique(np.floor(pts / cell).astype(np.int64), axis=0, return_inverse=True)
    inv = inv.ravel()
    verts = np.zeros((inv.max() + 1, 3))
    np.add.at(verts, inv, pts)
    verts /= np.bincount(inv)[:, None]
    faces = inv.reshape(-1, 3)
    ok = (faces[:, 0] != faces[:, 1]) & (faces[:, 1] != faces[:, 2]) & (faces[:, 0] != faces[:, 2])
    return verts, faces[ok]


def decimate(tris, keep):
    """Shape-preserving (quadric) decimation to `keep` fraction of the faces."""
    v, f = weld(tris, 0.0005)
    target = max(int(len(f) * keep), 120)
    if len(f) > target:
        v, f = fast_simplification.simplify(v.astype(np.float32), f.astype(np.int32),
                                            target_count=target)
    return np.asarray(v, float), np.asarray(f)


def normals(verts, faces):
    a, b, c = (verts[faces[:, i]] for i in range(3))
    fn = np.cross(b - a, c - a)
    vn = np.zeros_like(verts)
    for i in range(3):
        np.add.at(vn, faces[:, i], fn)
    return vn / np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)


def unit(v):
    v = np.asarray(v, float)
    return v / max(np.linalg.norm(v), 1e-12)


NAMES = {}  # FMA id -> anatomical name of each source file
CHILD = {}  # FMA id -> finer part id (a child in the anatomy.json tree)


class Body:
    def __init__(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        NAMES.update({m.get("fma", m["file"][:-4]): m["name"] for m in manifest["models"]})
        CHILD.update({m.get("fma", m["file"][:-4]): m["child"] for m in manifest["models"] if "child" in m})
        # float32 and one file at a time: the meshes are hundreds of MB
        raw = [(m["part"], m.get("fma", m["file"][:-4]), read_stl(MODELS / m["file"])) for m in manifest["models"]]
        lo = np.min([t.min((0, 1)) for _, _, t in raw], axis=0).astype(float)
        hi = np.max([t.max((0, 1)) for _, _, t in raw], axis=0).astype(float)
        self.center = (lo + hi) / 2
        self.scale = TARGET_HEIGHT / (hi[2] - lo[2])
        self.files = []
        while raw:
            part, fma, t = raw.pop(0)
            self.files.append((part, fma, self.to_scene(t)))
        self._cache = {}

    def to_scene(self, tris):
        d = (tris - self.center.astype(np.float32)) * np.float32(self.scale)
        d = d[..., [0, 2, 1]]
        d[..., 1] += np.float32(CENTER_Y)
        d[..., 2] *= -1
        return d

    def tris(self, *keys):
        """Triangles for part ids or FMA ids."""
        out = [t for p, f, t in self.files if p in keys or f in keys]
        if not out:
            raise KeyError(keys)
        return np.concatenate(out)

    def mesh(self, *keys, cell=0.0022):
        k = (keys, cell)
        if k not in self._cache:
            v, f = weld(self.tris(*keys), cell)
            self._cache[k] = (v, f, normals(v, f), cKDTree(v))
        return self._cache[k]

    def verts(self, *keys):
        return self.tris(*keys).reshape(-1, 3)


# ── Landmarks ────────────────────────────────────────────────────────────────
def extreme(pts, direction, ylo=0.0, yhi=1.0, mask=None):
    """Furthest vertex along `direction` within a height fraction of the bone."""
    lo, hi = pts[:, 1].min(), pts[:, 1].max()
    sel = (pts[:, 1] >= lo + (hi - lo) * ylo) & (pts[:, 1] <= lo + (hi - lo) * yhi)
    if mask is not None:
        sel &= mask(pts)
    p = pts[sel]
    d = p @ unit(direction)
    return p[d >= d.max() - 0.003].mean(0)


def axis_point(pts, y, band=0.012):
    """Cross-section centre of a bone (or bone group) at height y."""
    y = float(np.clip(y, pts[:, 1].min() + band / 2, pts[:, 1].max() - band / 2))
    sl = pts[np.abs(pts[:, 1] - y) < band]
    c = (sl.min(0) + sl.max(0)) / 2
    return np.array([c[0], y, c[2]])


def catmull(points, n):
    p = np.asarray(points, float)
    if len(p) == 2:
        return p[0] + (p[1] - p[0]) * np.linspace(0, 1, n)[:, None]
    ext = np.vstack([2 * p[0] - p[1], p, 2 * p[-1] - p[-2]])
    out = []
    for u in np.linspace(0, len(p) - 1, n):
        i = min(int(u), len(p) - 2)
        t = u - i
        a, b, c, d = ext[i:i + 4]
        out.append(0.5 * (2 * b + (c - a) * t + (2 * a - 5 * b + 4 * c - d) * t * t
                          + (3 * b - a - 3 * c + d) * t ** 3))
    return np.array(out)


def rnd(a):
    return np.round(np.asarray(a, float), 4).tolist()


# ── Joints: the articulating surfaces of the two bones ───────────────────────
def near_patch(body, a, b, dist, region=None):
    """Faces of mesh `a` lying within `dist` of mesh `b`."""
    va, fa, na, _ = body.mesh(*a)
    _, _, _, tb = body.mesh(*b)
    near = tb.query(va)[0] < dist
    if region is not None:
        near &= region(va)
    faces = fa[near[fa].all(1)]
    return (va + na * 0.0012)[faces]


def joint_patch(body, pairs):
    """pairs: (boneA keys, boneB keys, max gap, region). Both surfaces of each pair."""
    tris = []
    for a, b, dist, region in pairs:
        d = dist
        while True:
            got = [near_patch(body, a, b, d, region), near_patch(body, b, a, d, region)]
            if sum(len(g) for g in got) >= 60 or d > dist * 3:
                break
            d *= 1.25  # cartilage gap is wider than expected
        tris += got
    t = np.concatenate(tris)
    if not len(t):
        raise ValueError(f"empty joint surface: {pairs}")
    return weld(t, 0.0015)


def build_joints(body):
    out = {}
    V = body.verts

    def y_above(y):
        return lambda v: v[:, 1] > y

    def y_below(y):
        return lambda v: v[:, 1] < y

    def side_of(s):
        return lambda v: v[:, 0] * s > 0.005

    atlas, axis_v = ("FMA12519",), ("FMA12520",)
    for s, sfx in ((1, "l"), (-1, "r")):
        hum, rad, uln = (f"humerus_{sfx}",), (f"radius_{sfx}",), (f"ulna_{sfx}",)
        fem, tib, fib = (f"femur_{sfx}",), (f"tibia_{sfx}",), (f"fibula_{sfx}",)
        scap = (f"scapula_{sfx}",)
        humv = V(*hum)
        elbow_y = humv[:, 1].min() + 0.06
        out[f"shoulder_{sfx}"] = [(scap, hum, 0.009, y_above(humv[:, 1].max() - 0.08))]
        out[f"elbow_{sfx}"] = [(hum, rad + uln, 0.006, y_below(elbow_y))]
        out[f"wrist_{sfx}"] = [(rad, (f"carpals_{sfx}",), 0.007, None)]
        out[f"hip_{sfx}"] = [(fem, ("pelvis",), 0.008, y_above(V(*fem)[:, 1].max() - 0.09))]
        out[f"knee_{sfx}"] = [(fem, tib, 0.011, None)]
        out[f"ankle_{sfx}"] = [(tib + fib, (f"tarsals_{sfx}",), 0.007, None)]
        out[f"sacroiliac_{sfx}"] = [(("sacrum",), ("pelvis",), 0.005, side_of(s))]

    both = {k: [] for k in ("tmj", "sternoclavicular", "acromioclavicular",
                            "proximal_radioulnar", "distal_radioulnar",
                            "proximal_tibiofibular", "distal_tibiofibular")}
    for sfx in "lr":
        rad, uln = (f"radius_{sfx}",), (f"ulna_{sfx}",)
        tib, fib = (f"tibia_{sfx}",), (f"fibula_{sfx}",)
        ry, fy = V(*rad)[:, 1], V(*fib)[:, 1]
        both["tmj"].append((("mandible",), ("temporal_bone",), 0.006, y_above(1.40)))
        both["sternoclavicular"].append(((f"clavicle_{sfx}",), ("sternum",), 0.008, None))
        both["acromioclavicular"].append(((f"clavicle_{sfx}",), (f"scapula_{sfx}",), 0.006,
                                          lambda v: np.abs(v[:, 0]) > 0.12))
        both["proximal_radioulnar"].append((rad, uln, 0.005, y_above(ry.max() - 0.04)))
        both["distal_radioulnar"].append((rad, uln, 0.005, y_below(ry.min() + 0.04)))
        both["proximal_tibiofibular"].append((tib, fib, 0.005, y_above(fy.max() - 0.05)))
        both["distal_tibiofibular"].append((tib, fib, 0.007, y_below(fy.min() + 0.06)))
    out.update(both)
    out["atlanto_occipital"] = [(atlas, ("occipital_bone",), 0.005, None)]
    out["atlanto_axial"] = [(atlas, axis_v, 0.004, None)]
    out["pubic_symphysis"] = [(("FMA16587",), ("FMA16586",), 0.008, None)]

    result = {}
    for part, pairs in out.items():
        v, f = joint_patch(body, pairs)
        result[part] = [{"p": rnd(v.ravel()), "i": f.ravel().tolist()}]
        print(f"  joint {part:24s} {len(f):5d} faces")
    return result


# ── Small joints: every pair of bones that nearly touch ───────────────────────
def contacts(body, pairs, max_gap=0.008, region=None):
    """Facing surfaces for each (boneA, boneB) pair closer than `max_gap`."""
    tris = []
    for a, b in pairs:
        va, _, _, _ = body.mesh(a)
        _, _, _, tb = body.mesh(b)
        gap = tb.query(va if region is None else va[region(va)])[0]
        if not len(gap) or gap.min() > max_gap:
            continue  # these two do not articulate
        d = gap.min() + 0.0025
        tris += [near_patch(body, (a,), (b,), d, region), near_patch(body, (b,), (a,), d, region)]
    return tris


def build_small_joints(body):
    def files(part, *words):
        """FMA ids of the files of a part, optionally only those whose name has a word."""
        ids = [f for p, f, _ in body.files if p == part]
        return [f for f in ids if not words or any(w in NAMES[f] for w in words)]

    def cross(a, b):
        return [(x, y) for x in a for y in b]

    def behind(upper):
        v = body.mesh(upper)[0]
        limit = v[:, 2].min() + 0.55 * np.ptp(v[:, 2])
        return lambda pts: pts[:, 2] < limit  # articular processes, not the bodies

    spine = sorted(files("cervical") + files("thoracic") + files("lumbar"),
                   key=lambda f: -body.verts(f)[:, 1].mean())
    spine.remove("FMA12519")  # atlanto-axial has its own entry
    facet = []
    for upper, lower in zip(spine, spine[1:] + files("sacrum")):
        facet += contacts(body, [(upper, lower)], region=behind(upper))

    out = {"facet_joint": facet,
           "costovertebral": contacts(body, cross(files("ribs"), files("thoracic")), 0.007),
           "sternocostal": contacts(body, cross(files("costal_cartilage"), files("sternum")), 0.007),
           "interchondral": contacts(body, [
               (a, b) for a, b in itertools.combinations(files("costal_cartilage"), 2)
               if all(any(w in NAMES[f] for w in ("fifth", "sixth", "seventh")) for f in (a, b))], 0.012)}

    skull = [f for part in ("frontal_bone", "parietal_bone", "occipital_bone", "temporal_bone", "sphenoid_bone")
             for f in files(part)]
    out["skull_sutures"] = contacts(body, list(itertools.combinations(skull, 2)), 0.003)

    groups = {k: [] for k in ("intercarpal", "carpometacarpal", "metacarpophalangeal", "interphalangeal_hand",
                              "subtalar", "talocalcaneonavicular", "transverse_tarsal", "tarsometatarsal",
                              "metatarsophalangeal", "interphalangeal_foot")}
    for s in "lr":
        carpals, mc = files(f"carpals_{s}"), files(f"metacarpals_{s}")
        tarsals, mt = files(f"tarsals_{s}"), files(f"metatarsals_{s}")
        talus, nav, cuboid = (files(f"tarsals_{s}", w) for w in ("talus", "Navicular", "cuboid"))
        calc = files(f"calcaneus_{s}")
        groups["intercarpal"] += contacts(body, list(itertools.combinations(carpals, 2)), 0.005)
        groups["carpometacarpal"] += contacts(body, cross(carpals, mc), 0.006)
        for digits, meta, mp, ip in ((f"phalanges_hand_{s}", mc, "metacarpophalangeal", "interphalangeal_hand"),
                                     (f"phalanges_foot_{s}", mt, "metatarsophalangeal", "interphalangeal_foot")):
            prox = files(digits, "Proximal")
            middle, distal = files(digits, "Middle"), files(digits, "Distal")
            groups[mp] += contacts(body, cross(meta, prox))
            groups[ip] += contacts(body, cross(prox, middle + distal) + cross(middle, distal), 0.006)

        v = body.mesh(*talus)[0]
        mid = (v[:, 2].min() + v[:, 2].max()) / 2
        rear = lambda pts, mid=mid: pts[:, 2] < mid
        front = lambda pts, mid=mid: pts[:, 2] >= mid
        groups["subtalar"] += contacts(body, cross(talus, calc), region=rear)
        groups["talocalcaneonavicular"] += contacts(body, cross(talus, calc), region=front) + \
            contacts(body, cross(talus, nav))
        groups["transverse_tarsal"] += contacts(body, cross(talus, nav) + cross(calc, cuboid))
        groups["tarsometatarsal"] += contacts(body, cross(tarsals, mt), 0.006)
    out.update(groups)

    result = {}
    for part, tris in out.items():
        v, f = weld(np.concatenate(tris), 0.0008)
        result[part] = [{"p": rnd(v.ravel()), "i": f.ravel().tolist()}]
        print(f"  joint {part:24s} {len(f):5d} faces")
    return result


# ── Ligaments: bands anchored on bone, draped over it ────────────────────────
def drape(body, pts, bones, lift):
    """Push path points that sink into bone back out to `lift` above the surface."""
    v, _, n, tree = body.mesh(*bones)
    out = pts.copy()
    for i in range(1, len(pts) - 1):
        _, j = tree.query(out[i])
        h = (out[i] - v[j]) @ n[j]
        if h < lift:
            out[i] += n[j] * (lift - h)
    return out


def snap(body, point, bones, lift=0.001):
    v, _, n, tree = body.mesh(*bones)
    _, j = tree.query(point)
    return v[j] + n[j] * lift


def band(body, a, b, bones, width, thick, via=(), lift=0.003, side_hint=None, end_flare=0.45):
    pts = catmull([a, *via, b], 24)
    if bones:
        for _ in range(8):  # alternate draping and smoothing so the band has no kinks
            pts = drape(body, pts, bones, lift)
            pts[1:-1] = (pts[:-2] + pts[1:-1] * 2 + pts[2:]) / 4
    tan = np.gradient(pts, axis=0)
    mid = pts[len(pts) // 2]
    if side_hint is None:
        # width lies flat on the surface: perpendicular to path and outward normal
        v, _, n, tree = body.mesh(*bones)
        side_hint = np.cross(tan[len(tan) // 2], n[tree.query(mid)[1]])
    sides = []
    for t in tan:
        t = unit(t)
        s = np.asarray(side_hint, float)
        sides.append(unit(s - t * (s @ t)))
    return {"kind": "band", "pts": rnd(pts), "side": rnd(sides),
            "w": width, "t": thick, "flare": end_flare}


def build_ligaments(body):
    out = {}
    V = body.verts
    for s, sfx in ((1, "l"), (-1, "r")):
        fem, tib, fib = V(f"femur_{sfx}"), V(f"tibia_{sfx}"), V(f"fibula_{sfx}")
        pat, tal = V(f"patella_{sfx}"), V(f"tarsals_{sfx}")
        hum, scap = V(f"humerus_{sfx}"), V(f"scapula_{sfx}")
        lat, med = (s, 0, 0), (-s, 0, 0)
        femk = (f"femur_{sfx}", f"tibia_{sfx}", f"fibula_{sfx}")

        lat_epi = extreme(fem, lat, 0.03, 0.13)
        med_epi = extreme(fem, med, 0.03, 0.13)
        med_tib = extreme(tib, med, 0.84, 0.90)
        fib_head = extreme(fib, lat, 0.94, 1.0)
        knee_bones = np.concatenate([fem, tib, fib])

        def collateral(a, b, side, width, thick):
            """Span the joint gap, staying just outside the widest bone on the way."""
            via = []
            for t in (0.25, 0.5, 0.75):
                q = a + (b - a) * t
                sl = knee_bones[(np.abs(knee_bones[:, 1] - q[1]) < 0.008)
                                & (np.abs(knee_bones[:, 2] - q[2]) < 0.009)]
                if len(sl):
                    q[0] = side * max(q[0] * side, (sl[:, 0] * side).max() + 0.003)
                via.append(q)
            return band(body, a, b, None, width, thick, via=via, side_hint=(0, 0, 1))

        out[f"mcl_{sfx}"] = [collateral(med_epi, med_tib, -s, 0.017, 0.0035)]
        out[f"lcl_{sfx}"] = [collateral(lat_epi, fib_head, s, 0.008, 0.005)]

        knee_c = axis_point(fem, fem[:, 1].min() + 0.012)
        tib_top = axis_point(tib, tib[:, 1].max() - 0.008)
        plateau = tib[:, 1].max()
        notch_lat = knee_c + (s * 0.008, 0.006, -0.010)
        notch_med = knee_c + (-s * 0.008, 0.006, -0.002)
        acl_a = np.array([tib_top[0], plateau - 0.010, tib_top[2] + 0.012])
        pcl_a = np.array([tib_top[0], plateau - 0.016, tib_top[2] - 0.018])
        front = (s * 1.0, 0, 0)
        out[f"acl_{sfx}"] = [band(body, acl_a, notch_lat, None, 0.009, 0.006, side_hint=front)]
        out[f"pcl_{sfx}"] = [band(body, pcl_a, notch_med, None, 0.011, 0.007, side_hint=front)]

        pat_bottom = extreme(pat, (0, -1, 0.3))
        tubercle = extreme(tib, (0, 0, 1), 0.80, 0.90)
        out[f"patellar_lig_{sfx}"] = [band(body, pat_bottom + (0, 0.004, 0), tubercle,
                                           femk + (f"patella_{sfx}",), 0.022, 0.006, lift=0.002,
                                           side_hint=(1, 0, 0), end_flare=0.15)]

        mal = extreme(fib, (s, 0, 0.5), 0.02, 0.10)
        talus = V("FMA24483" if s > 0 else "FMA24482")
        talus_neck = extreme(talus, (s, 0, 0.8))
        out[f"atfl_{sfx}"] = [band(body, mal, talus_neck, (f"fibula_{sfx}", f"tarsals_{sfx}"),
                                   0.009, 0.003)]

        # Shoulder capsule: coracohumeral + three glenohumeral bands, each wrapped
        # around the humeral head
        top = hum[:, 1].max()
        cap = hum[hum[:, 1] > top - 0.045]
        head = (cap.min(0) + cap.max(0)) / 2
        radius = np.percentile(np.linalg.norm(cap - head, axis=1), 75)
        coracoid = extreme(scap, (0, 0, 1), 0.75, 1.0)

        def around(x, y, z, r=radius):
            return head + unit((s * x, y, z)) * r

        bands = []
        for start, end, w in (
            (coracoid, around(0.9, 0.35, 0.3), 0.011),
            (around(-0.65, 0.65, 0.4), around(0.45, 0.25, 0.85), 0.008),
            (around(-0.75, 0.15, 0.65), around(0.45, -0.25, 0.85), 0.011),
            (around(-0.75, -0.45, 0.5), around(0.35, -0.85, 0.45), 0.014),
        ):
            a = snap(body, start, (f"scapula_{sfx}",))
            b = snap(body, end, (f"humerus_{sfx}",))
            ua, ub = unit(a - head), unit(b - head)
            ra, rb = np.linalg.norm(a - head), np.linalg.norm(b - head)
            via = []
            for t in (0.25, 0.5, 0.75):
                r = max(ra + (rb - ra) * t, radius + 0.003)
                via.append(head + unit(ua * (1 - t) + ub * t) * r)
            bands.append(band(body, a, b, (f"humerus_{sfx}",), w, 0.0022, via=via, lift=0.0025))
        out[f"lig_shoulder_{sfx}"] = bands

        # Iliofemoral (Y ligament): AIIS → two points on the intertrochanteric line
        pel = V("FMA16587" if s > 0 else "FMA16586")
        head_y = fem[:, 1].max() - 0.02
        aiis = extreme(pel, (0, 0, 1), mask=lambda p: np.abs(p[:, 1] - (head_y + 0.045)) < 0.015)
        neck = axis_point(fem, head_y - 0.045)
        ilio = []
        for target in ((s * 0.012, 0.012, 0.03), (-s * 0.022, -0.035, 0.022)):
            end = snap(body, neck + target + (s * 0.02, 0, 0), (f"femur_{sfx}",))
            via = [(aiis + end) / 2 + (0, 0, 0.022)]
            ilio.append(band(body, aiis, end, ("pelvis", f"femur_{sfx}"), 0.017, 0.004, via=via))
        out[f"iliofemoral_{sfx}"] = ilio

    # Supraspinous ligament: tips of the spinous processes, C7 → sacrum
    tips = []
    for fma in ["FMA12525", "FMA9165", "FMA9187", "FMA9209", "FMA9248", "FMA9922",
                "FMA9945", "FMA9968", "FMA9991", "FMA10014", "FMA10037", "FMA10059",
                "FMA10081", "FMA13072", "FMA13073", "FMA13074", "FMA13075", "FMA13076"]:
        v = V(fma)
        mid = v[np.abs(v[:, 0]) < 0.008]
        tips.append(mid[mid[:, 2].argmin()] + (0, 0, -0.002))
    sac = V("sacrum")
    tips.append(extreme(sac, (0, 0, -1), 0.6, 0.85, mask=lambda p: np.abs(p[:, 0]) < 0.012))
    out["supraspinous_lig"] = [band(body, tips[0], tips[-1], None, 0.007, 0.004,
                                    via=tips[1:-1], side_hint=(1, 0, 0), end_flare=0.0)]
    pts = catmull(tips, 90)
    out["supraspinous_lig"][0].update(pts=rnd(pts), side=rnd([(1, 0, 0)] * len(pts)))
    return out


# ── Meridians: waypoints projected onto the real skin ────────────────────────
class Surface:
    """Ray target built from a triangle mesh."""

    def __init__(self, verts, faces):
        self.a = verts[faces[:, 0]]
        self.e1 = verts[faces[:, 1]] - self.a
        self.e2 = verts[faces[:, 2]] - self.a
        # bounding spheres, to skip triangles a ray cannot reach
        tri = verts[faces]
        self.mid = tri.mean(1)
        self.r2 = ((tri - self.mid[:, None]) ** 2).sum(2).max(1)

    def hits(self, origin, direction, near=0.0003):
        """Sorted ray distances to the mesh (Möller–Trumbore)."""
        d = unit(direction)
        w = self.mid - origin
        along = w @ d
        near_line = np.einsum("ij,ij->i", w, w) - along * along <= self.r2 * 1.01
        a, e1, e2 = self.a[near_line], self.e1[near_line], self.e2[near_line]
        p = np.cross(d, e2)
        det = np.einsum("ij,ij->i", e1, p)
        ok = np.abs(det) > 1e-12
        inv = np.where(ok, 1.0 / np.where(ok, det, 1), 0)
        tv = origin - a
        u = np.einsum("ij,ij->i", tv, p) * inv
        q = np.cross(tv, e1)
        v = (q @ d) * inv
        t = np.einsum("ij,ij->i", e2, q) * inv
        hit = ok & (u >= -1e-6) & (v >= -1e-6) & (u + v <= 1 + 1e-6) & (t > near)
        return np.sort(t[hit])


class Skin(Surface):
    def __init__(self, body, path):
        verts, faces = weld(body.to_scene(read_stl(path)), 0.005)
        self.verts, self.faces = verts, faces
        super().__init__(verts, faces)
        flesh_v, flesh_f = weld(np.concatenate([t for _, _, t in body.files]), 0.004)
        self.flesh = Surface(flesh_v, flesh_f)

    def cast(self, origin, direction):
        """Outer skin surface seen from an interior point.

        The mesh has inner shells, so take the last hit. Sideways (and upward)
        rays can go on into another limb, so those stop at the first cluster.
        """
        d = unit(direction)
        t = self.hits(origin, d)
        if not len(t):
            return None
        if abs(d[0]) < 0.5 and abs(d[1]) < 0.5:
            return origin + d * t[-1]
        far = t[0]
        for x in t[1:]:
            if x - far > 0.022:
                break
            far = x
        return origin + d * far

    def path(self, waypoints, step=0.012, lift=0.004):
        """waypoints: (interior origin, outward direction). Returns points on skin."""
        origins, dirs, dist = [], [], []

        def visible(o, d, h):
            """Pull a skin hit in to just above the muscle or bone beneath it."""
            depth = np.linalg.norm(h - o)
            under = self.flesh.hits(o, d)
            under = under[(under < depth) & (under > depth - 0.035)]
            return o + d * (under[-1] + 0.002) if len(under) else h

        def sample(o, d, fallback):
            h = self.cast(o, d)
            # a ray that escapes to another limb lands far off the chord
            if h is not None and np.linalg.norm(h - fallback) > 0.07:
                h = None
            if h is not None:
                h = visible(o, d, h)
            origins.append(o)
            dirs.append(d)
            dist.append(np.nan if h is None else np.linalg.norm(h - o))

        for (o0, d0), (o1, d1) in zip(waypoints, waypoints[1:]):
            h0, h1 = self.cast(o0, d0), self.cast(o1, d1)
            if h0 is None or h1 is None:
                raise ValueError(f"waypoint misses skin: {o0} {d0} / {o1} {d1}")
            n = max(2, int(np.linalg.norm(h1 - h0) / step))
            for t in np.linspace(0, 1, n, endpoint=False):
                sample(o0 + (o1 - o0) * t, unit(unit(d0) * (1 - t) + unit(d1) * t),
                       h0 + (h1 - h0) * t)
        o, d = waypoints[-1]
        sample(o, unit(d), self.cast(o, d))

        # Smooth the distance along each ray, not the points, so the line stays on
        # convex surfaces instead of cutting into them.
        dist = np.array(dist)
        i = np.arange(len(dist))
        ok = ~np.isnan(dist)
        dist = np.interp(i, i[ok], dist[ok])
        dist = ndimage.median_filter(dist, 5, mode="nearest")
        dist = ndimage.maximum_filter1d(dist, 3, mode="nearest")  # clear the bumps
        dist = ndimage.gaussian_filter1d(dist, 1.5, mode="nearest")
        pts = np.array(origins) + np.array(dirs) * (dist + lift)[:, None]
        for _ in range(3):
            pts[1:-1] = (pts[:-2] + pts[1:-1] * 2 + pts[2:]) / 4
        return pts


def build_meridians(body, skin):
    V = body.verts
    out = {}
    paths = {}

    def tube(pts):
        return {"kind": "tube", "pts": rnd(pts), "r": 0.0028}

    for s in (1, -1):
        sfx = "l" if s > 0 else "r"
        arm = V(f"humerus_{sfx}")
        fore = np.concatenate([V(f"radius_{sfx}"), V(f"ulna_{sfx}")])
        thigh, shin = V(f"femur_{sfx}"), np.concatenate([V(f"tibia_{sfx}"), V(f"fibula_{sfx}")])
        hand = V(f"phalanges_hand_{sfx}")
        foot = V(f"phalanges_foot_{sfx}")

        def d(az, up=0.0):
            """Direction by azimuth: 0 front, 90 lateral, 180 back, 270 medial."""
            a = np.radians(az)
            return np.array([s * np.sin(a), up, np.cos(a)])

        def trunk(x, y, az, up=0.0):
            return (np.array([s * x, y, -0.02]), d(az, up))

        def A(y, az):
            return (axis_point(arm, y), d(az))

        def F(y, az):
            return (axis_point(fore, y), d(az))

        def T(y, az):
            return (axis_point(thigh, y), d(az))

        def L(y, az):
            return (axis_point(shin, y), d(az))

        def finger(bone, az):
            """Finger tip by FMA id; az picks the face of the digit."""
            v = V(bone)
            c = axis_point(v, v[:, 1].min() + 0.006, 0.006)
            return (c, d(az))

        def toe(fma, direction):
            v = V(fma)
            c = (v.min(0) + v.max(0)) / 2
            return (c, np.array(direction, float) * (s, 1, 1))

        def head(x, y, z):
            c = np.array([0, 1.49, -0.012])
            return (c, unit(np.array([s * x, y, z]) - c))

        thumb, index, middle, ring, little = (
            ("FMA23951", "FMA23953", "FMA23955", "FMA23957", "FMA23959") if s > 0 else
            ("FMA24459", "FMA24460", "FMA24461", "FMA24462", "FMA24463"))
        big, second, fourth, fifth = (
            ("FMA32651", "FMA32653", "FMA32657", "FMA32659") if s > 0 else
            ("FMA32650", "FMA32652", "FMA32656", "FMA32658"))
        for need in (big, second, fourth, fifth):
            V(need)

        hy, fy = arm[:, 1], fore[:, 1]
        sole = foot[:, 1].min() + 0.02
        ankle = V(f"tarsals_{sfx}")[:, 1].max()

        side = {
            "lung_meridian": [
                trunk(0.115, 1.19, 0), trunk(0.135, 1.225, 10), A(1.14, 25), A(1.02, 30),
                A(0.91, 30), F(0.82, 35), F(0.70, 40), F(0.63, 45), finger(thumb, 60)],
            "pericardium_meridian": [
                trunk(0.10, 1.11, 20), trunk(0.135, 1.14, 40), A(1.11, 330), A(1.00, 350),
                A(0.91, 0), F(0.80, 0), F(0.65, 0), finger(middle, 0)],
            "heart_meridian": [
                A(1.13, 270), A(1.02, 300), A(0.91, 315), F(0.80, 315), F(0.70, 310),
                F(0.63, 305), finger(little, 315)],
            "large_intestine_meridian": [
                finger(index, 90), F(0.62, 110), F(0.72, 105), F(0.82, 100), A(0.91, 90),
                A(1.01, 100), A(1.12, 100), trunk(0.17, 1.23, 80, 0.8),
                trunk(0.09, 1.27, 30, 0.9), head(0.06, 1.37, 0.03), head(0.04, 1.40, 0.09),
                head(0.018, 1.44, 0.12)],
            "sanjiao_meridian": [
                finger(ring, 180), F(0.62, 165), F(0.72, 170), F(0.82, 170), A(0.91, 180),
                A(1.02, 160), A(1.13, 145), trunk(0.13, 1.25, 180, 0.6),
                trunk(0.07, 1.27, 160, 0.9), head(0.09, 1.40, -0.03), head(0.10, 1.47, -0.03),
                head(0.09, 1.50, 0.03), head(0.06, 1.50, 0.09)],
            "small_intestine_meridian": [
                finger(little, 135), F(0.62, 225), F(0.72, 225), F(0.82, 225), A(0.91, 215),
                A(1.02, 190), A(1.13, 180), trunk(0.13, 1.17, 180), trunk(0.08, 1.21, 180),
                trunk(0.04, 1.27, 180, 0.4), head(0.07, 1.39, 0.0), head(0.07, 1.43, 0.08),
                head(0.085, 1.45, 0.0)],
            "stomach_meridian": [
                head(0.033, 1.455, 0.12), head(0.03, 1.41, 0.12), head(0.045, 1.375, 0.08),
                trunk(0.04, 1.29, 20), trunk(0.095, 1.23, 0), trunk(0.095, 1.12, 0),
                trunk(0.048, 1.02, 0), trunk(0.048, 0.86, 0), trunk(0.06, 0.70, 0),
                T(0.55, 20), T(0.35, 30), T(0.19, 35), L(0.05, 40), L(-0.12, 35), L(-0.24, 15),
                toe(second, (0, 1, 0.1))],
            "kidney_meridian": [
                (axis_point(foot, sole, 0.03) * (0.82, 0, 0) + (0, -0.31, 0.015),
                 np.array([0.0, -1.0, 0.0])),
                L(ankle - 0.04, 270), L(-0.22, 235), L(-0.08, 235), L(0.08, 240),
                T(0.19, 225), T(0.35, 250), T(0.52, 290), trunk(0.022, 0.68, 0),
                trunk(0.022, 0.86, 0), trunk(0.022, 1.02, 0), trunk(0.045, 1.09, 0),
                trunk(0.045, 1.22, 0)],
            "spleen_meridian": [
                toe(big, (-1, 0.3, 0.2)), L(ankle - 0.03, 300), L(-0.18, 290), L(-0.04, 290),
                L(0.09, 290), T(0.20, 300), T(0.36, 320), T(0.52, 340), trunk(0.085, 0.72, 0),
                trunk(0.10, 0.86, 0), trunk(0.10, 1.00, 0), trunk(0.13, 1.09, 20),
                trunk(0.13, 1.19, 30), trunk(0.11, 1.08, 80)],
            "liver_meridian": [
                toe(big, (0.3, 1, 0)), L(ankle - 0.01, 340), L(-0.15, 310), L(-0.02, 300),
                L(0.11, 270), T(0.20, 270), T(0.36, 290), T(0.52, 310), trunk(0.04, 0.68, 0),
                trunk(0.09, 0.80, 20), trunk(0.11, 0.93, 60), trunk(0.10, 1.04, 30),
                trunk(0.075, 1.09, 15)],
            "gallbladder_meridian": [
                head(0.08, 1.475, 0.08), head(0.11, 1.46, 0.0), head(0.085, 1.56, 0.02),
                head(0.075, 1.54, -0.10), head(0.05, 1.44, -0.10), trunk(0.09, 1.28, 150, 0.9),
                trunk(0.09, 1.21, 90), trunk(0.09, 1.07, 90), trunk(0.07, 0.92, 90),
                trunk(0.09, 0.78, 90), T(0.62, 100), T(0.45, 90), T(0.25, 90), L(0.07, 90),
                L(-0.10, 75), L(-0.24, 70), toe(fourth, (0.2, 1, 0))],
            "bladder_meridian": [
                head(0.014, 1.48, 0.11), head(0.022, 1.57, 0.08), head(0.022, 1.60, -0.02),
                head(0.025, 1.53, -0.12), head(0.028, 1.43, -0.10), trunk(0.033, 1.28, 180),
                trunk(0.033, 1.10, 180), trunk(0.033, 0.92, 180), trunk(0.033, 0.76, 180),
                trunk(0.06, 0.66, 180), T(0.52, 180), T(0.33, 180), T(0.17, 180),
                L(0.04, 180), L(-0.12, 170), L(-0.23, 130),
                (V(f"calcaneus_{sfx}").mean(0), d(95)),
                toe(fifth, (1, 0.5, 0))],
        }
        for name, wps in side.items():
            pts = skin.path(wps)
            paths.setdefault(name, []).append(tube(pts))
        print(f"  meridians {sfx} done")
    out.update(paths)

    def mid(y, z_sign, z0=-0.02):
        return (np.array([0.0, y, z0]), np.array([0.0, 0.0, z_sign]))

    def headmid(y, z):
        c = np.array([0, 1.49, -0.012])
        return (c, unit(np.array([0, y, z]) - c))

    gv = [mid(0.66, -1), mid(0.76, -1), mid(0.95, -1), mid(1.15, -1), mid(1.30, -1),
          headmid(1.40, -0.12), headmid(1.50, -0.14), headmid(1.60, -0.08),
          headmid(1.63, 0.01), headmid(1.58, 0.11), headmid(1.48, 0.14), headmid(1.425, 0.13)]
    cv = [mid(0.66, 1), mid(0.76, 1), mid(0.95, 1), mid(1.10, 1), mid(1.22, 1),
          mid(1.31, 1, 0.0), headmid(1.37, 0.09), headmid(1.395, 0.11)]
    out["governing_vessel"] = [tube(skin.path(gv))]
    out["conception_vessel"] = [tube(skin.path(cv))]
    for t in out["governing_vessel"] + out["conception_vessel"]:
        t["r"] = 0.0032
    return out


# ── Nerves: deep courses expressed relative to the bones they follow ─────────
def build_nerves(body):
    V = body.verts
    out = {}

    def tube(points, r=0.0032, taper=0.55):
        pts = catmull(points, max(24, len(points) * 10))
        return {"kind": "tube", "pts": rnd(pts), "r": r, "taper": taper}

    brachial = []
    for s in (1, -1):
        sfx = "l" if s > 0 else "r"
        hum, rad, uln = V(f"humerus_{sfx}"), V(f"radius_{sfx}"), V(f"ulna_{sfx}")
        fem, tib, fib = V(f"femur_{sfx}"), V(f"tibia_{sfx}"), V(f"fibula_{sfx}")

        def at(bone, y, dx=0.0, dz=0.0):
            """Point beside a bone; dx is lateral(+)/medial(-)."""
            return axis_point(bone, y) + (s * dx, 0, dz)

        def x(px, y, z):
            return np.array([s * px, y, z])

        clav = V(f"clavicle_{sfx}")
        under_clav = axis_point(clav[np.abs(clav[:, 0] - s * 0.10) < 0.02], 1.245, 0.03)
        axilla = at(hum, 1.15, -0.028, 0.0)

        # C5–T1 roots converging under the clavicle into the axilla
        for fma, y in (("FMA12523", 0), ("FMA12524", 0), ("FMA12525", 0), ("FMA9165", 0)):
            v = V(fma)
            root = np.array([s * 0.016, (v[:, 1].min() + v[:, 1].max()) / 2, v[:, 2].mean() + 0.012])
            brachial.append(tube([root, (root + under_clav) / 2 + (0, 0.008, -0.006),
                                  under_clav + (0, -0.014, -0.004), axilla], 0.0028, 0.9))

        hb = hum[:, 1].min()
        rb, rt = rad[:, 1].min(), rad[:, 1].max()
        ub = uln[:, 1].min()
        out[f"median_{sfx}"] = [tube([
            axilla, at(hum, 1.05, -0.020, 0.012), at(hum, hb + 0.05, -0.006, 0.026),
            (at(rad, rt - 0.06) + at(uln, rt - 0.06)) / 2 + (0, 0, 0.012),
            (at(rad, 0.70) + at(uln, 0.70)) / 2 + (0, 0, 0.014),
            (at(rad, rb + 0.01) + at(uln, ub + 0.01)) / 2 + (0, 0, 0.022),
            x(0.308, 0.585, 0.035), x(0.318, 0.545, 0.055)])]
        out[f"ulnar_{sfx}"] = [tube([
            axilla, at(hum, 1.04, -0.022, -0.006), at(hum, hb + 0.035, -0.033, -0.012),
            at(uln, 0.82, -0.012, 0.008), at(uln, 0.70, -0.010, 0.012),
            at(uln, ub + 0.008, -0.004, 0.022), x(0.290, 0.575, 0.038), x(0.282, 0.535, 0.055)])]
        out[f"radial_{sfx}"] = [tube([
            axilla, at(hum, 1.11, -0.010, -0.022), at(hum, 1.04, 0.012, -0.022),
            at(hum, 0.98, 0.022, -0.004), at(hum, hb + 0.03, 0.022, 0.018),
            at(rad, 0.80, 0.014, 0.008), at(rad, 0.69, 0.014, 0.004),
            at(rad, rb + 0.008, 0.012, -0.004), x(0.345, 0.575, 0.020)])]

        head_y = fem[:, 1].max()
        root = x(0.035, 0.73, -0.075)
        notch = x(0.068, 0.67, -0.078)
        gluteal = x(0.092, head_y - 0.075, -0.068)
        knee = fem[:, 1].min()
        popliteal = at(fem, knee + 0.11, 0.0, -0.035)
        out[f"sciatic_{sfx}"] = [tube([
            root, notch, gluteal, at(fem, 0.45, -0.014, -0.038), at(fem, 0.32, -0.010, -0.038),
            popliteal], 0.0065, 0.75)]
        out[f"tibial_{sfx}"] = [tube([
            popliteal, at(tib, 0.11, 0.004, -0.032), at(tib, 0.02, 0.0, -0.030),
            at(tib, -0.12, -0.002, -0.024), at(tib, -0.23, -0.014, -0.022),
            x(0.078, -0.315, -0.040), x(0.095, -0.342, 0.010), x(0.110, -0.345, 0.055)],
            0.0045, 0.6)]
        fh = axis_point(fib, fib[:, 1].max() - 0.025)
        out[f"common_peroneal_{sfx}"] = [tube([
            popliteal, at(fem, knee + 0.01, 0.030, -0.030), fh + (s * 0.006, 0, -0.018),
            fh + (s * 0.016, -0.025, 0.004), at(tib, -0.02, 0.026, 0.020),
            at(tib, -0.16, 0.016, 0.026), at(tib, -0.265, 0.004, 0.032),
            x(0.100, -0.318, 0.045)], 0.0036, 0.55)]
        out[f"femoral_{sfx}"] = [tube([
            x(0.035, 0.80, -0.030), x(0.075, 0.72, 0.005), x(0.090, 0.64, 0.045),
            at(fem, 0.54, -0.022, 0.040), at(fem, 0.40, -0.035, 0.022),
            at(fem, 0.25, -0.036, 0.002)], 0.0045, 0.45)]

    out["brachial_plexus"] = brachial

    # Thorax: vagus and phrenic run beside the midline structures
    def p(*a):
        return np.array(a, float)

    out["vagus_nerve"] = [tube([
        p(s * 0.030, 1.425, -0.020), p(s * 0.028, 1.33, 0.004), p(s * 0.022, 1.23, -0.004),
        p(s * 0.016, 1.13, -0.022), p(s * 0.010, 1.02, -0.008), p(s * 0.016, 0.96, 0.030)],
        0.0026, 0.6) for s in (1, -1)]
    out["phrenic_nerve"] = [tube([
        p(s * 0.022, 1.355, -0.028), p(s * 0.032, 1.27, 0.010), p(s * 0.040, 1.18, 0.040),
        p(s * 0.052, 1.09, 0.052), p(s * 0.068, 1.035, 0.040)], 0.0022, 0.7) for s in (1, -1)]
    return out


# ── Schematic bones/muscles and the ghost skin: decimated real meshes ────────
def build_schematic(body, part_layer):
    out = {}
    for group, fma, tris in body.files:
        part = CHILD.get(fma, group)  # one mesh per leaf; parents are the union
        v, f = decimate(tris, 0.05 if part_layer.get(part) == "muscle" and not part.startswith(("calcaneal", "iliotibial")) else 0.1)
        out.setdefault(part, []).append({"p": rnd(v.ravel()), "i": f.ravel().tolist()})
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skin", default=MODELS / "FMA7163.stl", help="path to BodyParts3D FMA7163.stl")
    args = ap.parse_args()

    body = Body()
    anatomy = json.loads((ROOT / "data" / "anatomy.json").read_text(encoding="utf-8"))
    part_layer = {p["id"]: p["layer"] for p in anatomy["parts"]}

    print("joints"); meshes = build_joints(body)
    meshes.update(build_small_joints(body))
    print("schematic"); meshes.update(build_schematic(body, part_layer))
    print("ligaments"); curves = build_ligaments(body)
    print("nerves"); curves.update(build_nerves(body))
    print("meridians")
    skin = Skin(body, args.skin)
    curves.update(build_meridians(body, skin))
    gv, gf = decimate(skin.verts[skin.faces], 0.04)

    unknown = sorted((set(meshes) | set(curves)) - set(part_layer))
    if unknown:
        raise SystemExit(f"ids missing from anatomy.json: {unknown}")

    out = {
        "transform": {"scale": body.scale, "center": body.center.tolist(), "centerY": CENTER_Y},
        "meshes": meshes,
        "curves": curves,
        "ghost": {"p": rnd(gv.ravel()), "i": gf.ravel().tolist()},
    }
    dest = ROOT / "data" / "geometry.json"
    dest.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"wrote {dest} ({dest.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
