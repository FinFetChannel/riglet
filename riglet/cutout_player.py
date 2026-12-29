"""cutout_player.py -- self-contained, rig-driven cutout animation for pygame.

On-demand rendering: one CutoutModel (geometry) drives any number of Clips
(rig.json keyframe sets). Nothing is baked; render() computes a frame at any
time t, so you can scrub, blend, and switch animations on one model.

Portable: only pygame-ce + stdlib. Reads config.json, rig.json, and the PNGs.

    model = CutoutModel("model/config.json", scale=1.0)
    idle  = model.clip("clips/idle.json", name="idle")
    anim  = Animator(model, idle)

    anim.update(dt)
    anim.draw(screen, pos=(400, 560), mouth_shape="X")
"""

import bisect
import copy
import json
import math
import os
import random
from collections import OrderedDict

import pygame

from .lipsync import make_shape_lookup

CANVAS_W = 800
CANVAS_H = 800

POSE_KEYS = ("dx", "dy", "angle", "scale", "mirror", "blink", "variant")
POSE_ZERO = {"dx": 0.0, "dy": 0.0, "angle": 0.0, "scale": 1.0,
             "mirror": 0.0, "blink": 0.0, "variant": 0.0}

_IMAGE_CACHE = {}


# ---------------- json ----------------
def _read_json(path):
    with open(path) as f:
        return json.load(f)


# ---------------- blink ----------------
_BLINK_MIN, _BLINK_MAX, _BLINK_DUR = 2.0, 5.0, 0.12
_BLINK = None


def _blink_intervals():
    global _BLINK
    if _BLINK is None:
        random.seed(12345)
        out, t = [], random.uniform(_BLINK_MIN, _BLINK_MAX)
        while t < 3600.0:
            out.append(t)
            t += _BLINK_DUR + random.uniform(_BLINK_MIN, _BLINK_MAX)
        _BLINK = out
    return _BLINK


def blink_at(t):
    for s in _blink_intervals():
        if s <= t < s + _BLINK_DUR:
            return True
        if s > t:
            break
    return False


# ---------------- pose sampling ----------------
# fields consumed as thresholds/indices — they step at keyframes rather
# than interpolating (a variant/mirror/blink swap shouldn't ease through
# fractional values mid-interval)
_DISCRETE_KEYS = ("variant", "mirror", "blink")


def sample_pose(times, poses, t, period=None):
    if not times:
        return dict(POSE_ZERO)
    if period:
        t %= period
        times = [x - period for x in times] + times + [x + period for x in times]
        poses = poses + poses + poses
    if t <= times[0]:
        return dict(poses[0])
    if t >= times[-1]:
        return dict(poses[-1])
    i = bisect.bisect_right(times, t)
    t0, t1 = times[i - 1], times[i]
    f = (t - t0) / (t1 - t0)
    p0, p1 = poses[i - 1], poses[i]
    return {k: (p0[k] if k in _DISCRETE_KEYS
                else p0[k] + (p1[k] - p0[k]) * f) for k in POSE_KEYS}


# ---------------- affine ----------------
def mat_mul(p, l):
    a, b, c, d, e, f = p
    A, B, C, D, E, F = l
    return (a * A + b * C, a * B + b * D,
            c * A + d * C, c * B + d * D,
            a * E + b * F + e, c * E + d * F + f)


def mat_apply(m, x, y):
    a, b, c, d, e, f = m
    return (a * x + b * y + e, c * x + d * y + f)


def mat_inv(m):
    a, b, c, d, e, f = m
    det = a * d - b * c
    ia, ib = d / det, -b / det
    ic, id_ = -c / det, a / det
    return (ia, ib, ic, id_, -(ia * e + ib * f), -(ic * e + id_ * f))


def mat_lin_inv(m):
    """Inverse of the linear part only (for world->parent-space deltas)."""
    a, b, c, d = m[0], m[1], m[2], m[3]
    det = a * d - b * c
    return (d / det, -b / det, -c / det, a / det)


def lin_apply(lin, x, y):
    a, b, c, d = lin
    return (a * x + b * y, c * x + d * y)


def part_src_to_local(cfg):
    px, py = cfg.get("pivot", [0, 0])
    s = float(cfg.get("scale", 1.0))
    ang = math.radians(float(cfg.get("angle", 0.0)))
    mirror = bool(cfg.get("mirror", False))
    limb = bool(cfg.get("limb", False))
    ca, sa = math.cos(ang), math.sin(ang)

    def base(du, dv):
        if mirror:
            du = -du
        return (s * dv, -s * du) if limb else (s * du, s * dv)

    def rot(v):
        x, y = v
        return (ca * x - sa * y, sa * x + ca * y)

    c1, c2 = rot(base(1.0, 0.0)), rot(base(0.0, 1.0))
    a, b, c, d = c1[0], c2[0], c1[1], c2[1]
    return (a, b, c, d, -(a * px + b * py), -(c * px + d * py))


def part_variant_paths(image, base, bone_name):
    """Sorted [(label, path)] variant images for a part.

    A variant is any file next to the base image named ``<bone>_<label>``
    (specific to this bone, e.g. ``handL_pointing.png``) or ``<stem>_<label>``
    (shared by every part using the same image, e.g. ``hand_pointing.png``).
    Bone-specific files win when both exist for a label.
    """
    stem, ext = os.path.splitext(image)
    ext = ext.lower() or ".png"
    shared, specific = {}, {}
    try:
        names = os.listdir(base)
    except OSError:
        return []
    for fn in names:
        fstem, fext = os.path.splitext(fn)
        if fext.lower() != ext:
            continue
        label = None
        target = None
        if bone_name and fstem.startswith(bone_name + "_"):
            label = fstem[len(bone_name) + 1:]
            target = specific
        elif fstem.startswith(stem + "_"):
            label = fstem[len(stem) + 1:]
            target = shared
        # closed sprites ("*_closed", "*_<label>_closed" and the
        # open->closed rename) are blink art, never variants
        if label and not (label == "closed" or label.startswith("closed_")):
            target[label] = os.path.join(base, fn)
    merged = dict(shared)
    merged.update(specific)
    return sorted(merged.items())


def blit_similarity(target, surf, mat, pivot):
    a, b, c, d, e, f = mat
    k = math.hypot(a, c)
    if k <= 1e-6:
        return
    theta = math.atan2(c, a)
    rot = pygame.transform.rotozoom(surf, -math.degrees(theta), k)

    w, h = surf.get_size()
    px, py = pivot
    sx, sy = px * k - w * k / 2.0, py * k - h * k / 2.0
    ct, st = math.cos(theta), math.sin(theta)
    ox, oy = ct * sx - st * sy, st * sx + ct * sy
    rw, rh = rot.get_size()

    Px = a * px + b * py + e
    Py = c * px + d * py + f
    target.blit(rot, (round(Px - (rw / 2.0 + ox)),
                      round(Py - (rh / 2.0 + oy))))


# ---------------- shared asset loading / draw helpers ----------------
# Used by both CutoutModel (runtime) and pg_render (editors) so the two
# render paths can't drift apart.

def closed_path(image, base):
    """Closed-blink sprite for an image, or None."""
    stem, ext = os.path.splitext(image)
    for cand in (stem.replace("open", "closed", 1), stem + "_closed"):
        p = os.path.join(base, cand + ext)
        if os.path.exists(p):
            return p
    return None


def resolve_part_image(image, part_dir, mouth_dir):
    """Resolve a part image: part_dir first, mouth_dir as fallback.
    Returns (base_dir, path)."""
    path = os.path.join(part_dir, image)
    if os.path.exists(path):
        return part_dir, path
    alt = os.path.join(mouth_dir, image)
    if os.path.exists(alt):
        return mouth_dir, alt
    return part_dir, path


def load_part_entry(pcfg, part_dir, mouth_dir, bone_name, loader):
    """One part's {"surface", "cfg", ["closed"], ["variants"]} or None.

    ``loader`` maps a path to a surface (cached or not). Variants are
    (label, surface[, closed_surface]) tuples.
    """
    image = pcfg.get("image")
    if not image:
        return None
    base, path = resolve_part_image(image, part_dir, mouth_dir)
    if not os.path.exists(path):
        return None
    try:
        surf = loader(path)
    except (pygame.error, OSError):
        return None
    entry = {"surface": surf, "cfg": pcfg}
    closed = closed_path(image, base)
    if closed:
        try:
            entry["closed"] = loader(closed)
        except (pygame.error, OSError):
            pass
    variants = []
    for label, vpath in part_variant_paths(image, base, bone_name):
        try:
            vsurf = loader(vpath)
        except (pygame.error, OSError):
            continue
        vclosed = None
        vc = closed_path(os.path.basename(vpath), base)
        if vc:
            try:
                vclosed = loader(vc)
            except (pygame.error, OSError):
                pass
        variants.append((label, vsurf, vclosed))
    if variants:
        entry["variants"] = variants
    return entry


def load_mouth_sets(mouth_dir, loader):
    """[(name, {shape: surf})] — subdirs of mouth_dir are named sets
    (e.g. mouths/front/A.png, mouths/side/A.png) selected by the mouth
    node's 'variant' key; flat PNGs form a single 'default' set.
    'default' sorts first, then alphabetically."""
    d = mouth_dir
    if not os.path.isdir(d):
        return []
    try:
        entries = sorted(os.listdir(d))
    except OSError:
        return []
    sets = {}
    top = [f for f in entries if f.endswith(".png")]
    if top:
        sets["default"] = {
            fn[:-4]: loader(os.path.join(d, fn)) for fn in top}
    for sub in entries:
        sd = os.path.join(d, sub)
        if not os.path.isdir(sd):
            continue
        pngs = [f for f in sorted(os.listdir(sd)) if f.endswith(".png")]
        if pngs:
            sets[sub] = {fn[:-4]: loader(os.path.join(sd, fn))
                         for fn in pngs}
    return sorted(sets.items(),
                  key=lambda kv: (kv[0] != "default", kv[0]))


def part_surface(entry, variant, is_eye, blink):
    """Surface to draw for a part entry at a discrete variant index."""
    surf = entry["surface"]
    vi = max(0, int(variant + 0.5))
    if vi > 0 and entry.get("variants"):
        v = entry["variants"][min(vi, len(entry["variants"])) - 1]
        surf = v[1]
        if is_eye and blink and len(v) > 2 and v[2] is not None:
            surf = v[2]
    elif is_eye and blink and "closed" in entry:
        surf = entry["closed"]
    return surf


def mouth_surface(msets, variant, shape):
    """Surface for a mouth set index + viseme shape, or None.

    ``msets`` is a list of {shape: surf} dicts (see load_mouth_sets)."""
    if not shape or not msets:
        return None
    vi = max(0, int(variant + 0.5))
    m = msets[min(vi, len(msets) - 1)]
    d = m[1] if isinstance(m, (list, tuple)) else m
    return d.get(shape)


def draw_part(target, cfg, surf, world_m, pose_mirror):
    """Blit a part surface through its local transform + world matrix."""
    px, py = cfg.get("pivot", [0, 0])
    if bool(cfg.get("mirror")) != bool(pose_mirror):
        surf = pygame.transform.flip(surf, True, False)
        px = surf.get_width() - px
    local = part_src_to_local(dict(cfg, mirror=False, pivot=[px, py]))
    blit_similarity(target, surf, mat_mul(world_m, local), (px, py))


# ---------------- skeleton + rig ----------------
# fields a config["nodes"] entry may define; anything else is dropped
_NODE_NUMERIC = ("x", "y", "a0")


def _norm_node(raw):
    node = {"name": str(raw.get("name", "")).strip(),
            "parent": (str(raw["parent"]) if raw.get("parent") else None),
            "role": str(raw.get("role") or "")}
    for key in _NODE_NUMERIC:
        try:
            node[key] = float(raw.get(key, 0.0))
        except (TypeError, ValueError):
            node[key] = 0.0
    if isinstance(raw.get("part"), dict):
        node["part"] = copy.deepcopy(raw["part"])
    return node


def _depth(node, by_name):
    d, p, seen = 0, node["parent"], set()
    while p in by_name and p not in seen:
        seen.add(p)
        d += 1
        p = by_name[p]["parent"]
    return d


def normalize_nodes(raw_nodes):
    """config['nodes'] entries -> bone dicts, parents before children."""
    built, seen = [], set()
    for raw in raw_nodes or []:
        if not isinstance(raw, dict):
            continue
        node = _norm_node(raw)
        if node["name"] and node["name"] not in seen:
            seen.add(node["name"])
            built.append(node)
    by_name = {n["name"]: n for n in built}
    built.sort(key=lambda n: _depth(n, by_name))
    return built


class KeyRig:
    """Keyframed skeleton: name -> sorted [(t, pose)] plus lookup index.

    Base for both the runtime clip rig (arbitrary model bones) and the
    editor's Rig (BONES global + key editing)."""

    def __init__(self, bones):
        self.bones = bones
        self.by_name = {b["name"]: b for b in bones}
        self.keys = {b["name"]: [] for b in bones}
        self.times = {b["name"]: [] for b in bones}
        self.period = None

    def set_keys(self, name, kf):
        if name not in self.keys:
            return
        kf = sorted(((float(t), {k: float(p.get(k, POSE_ZERO[k]))
                                 for k in POSE_KEYS}) for t, p in kf),
                    key=lambda kp: kp[0])
        self.keys[name] = kf
        self.times[name] = [t for t, _ in kf]

    def pose(self, name, t):
        if name not in self.keys:
            return dict(POSE_ZERO)
        return sample_pose(self.times[name],
                           [p for _, p in self.keys[name]], t, self.period)

    def compute_world(self, t):
        world = {}
        for b in self.bones:
            p = self.pose(b["name"], t)
            th = math.radians(b["a0"] + p["angle"])
            s = p["scale"]
            c, sn = math.cos(th), math.sin(th)
            local = (c * s, -sn * s, sn * s, c * s,
                     b["x"] + p["dx"], b["y"] + p["dy"])
            pm = world.get(b["parent"]) if b["parent"] else None
            m = mat_mul(pm["M"], local) if pm else local
            angle = (pm["angle"] if pm else 0.0) + b["a0"] + p["angle"]
            world[b["name"]] = {"M": m, "angle": angle}
        return world


def _load(path):
    surf = _IMAGE_CACHE.get(path)
    if surf is None:
        surf = pygame.image.load(path)
        if pygame.display.get_init() and pygame.display.get_surface() \
                and hasattr(surf, "convert_alpha"):
            surf = surf.convert_alpha()
        _IMAGE_CACHE[path] = surf
    return surf


def _resolve_clip_audio(raw, rig_path):
    """Resolve a rig JSON 'audio' path: beside the JSON, project root, cwd."""
    if not raw:
        return None
    if os.path.isabs(raw):
        return raw if os.path.exists(raw) else None
    base = os.path.dirname(os.path.abspath(rig_path))
    for cand in (os.path.join(base, raw),
                 os.path.join(os.path.dirname(base), raw),
                 raw):
        if os.path.exists(cand):
            return cand
    return None


def _shape_lookup(cues):
    """shape_at(t) closure from [(start, shape), ...], or None."""
    try:
        cues = [(float(s), v) for s, v in cues]
    except (TypeError, ValueError):
        return None
    if not cues:
        return None
    return make_shape_lookup(cues)


def _cues_cache_lookup(audio_path):
    """mouth shape_at(t) from a '<audio>.cues.json' cache, or None."""
    cache = str(audio_path) + ".cues.json"
    if not os.path.exists(cache):
        return None
    try:
        with open(cache) as f:
            cues = json.load(f)["cues"]
    except (OSError, ValueError, KeyError):
        return None
    return _shape_lookup(cues)


# ---------------- clip ----------------
class Clip:
    """One animation (rig.json): keyframes + period, bound to a model."""

    def __init__(self, model, rig_path, name=None, fps=24):
        data = _read_json(rig_path)
        self.name = name or os.path.splitext(os.path.basename(rig_path))[0]
        self.fps = fps

        self.rig = KeyRig(model.bones)
        period = 0.0
        for bone_name, kf in data.get("keyframes", {}).items():
            self.rig.set_keys(bone_name, kf)
            if kf:
                period = max(period, max(t for t, _ in kf))
        # cycle exports carry an explicit loop length that can exceed the
        # last keyframe time — prefer it so Animator/sample_pose wrap right
        declared = data.get("period")
        if declared:
            period = float(declared)
        self.rig.period = period or None
        self.period = period or 1.0
        self.audio = _resolve_clip_audio(data.get("audio"), rig_path)
        self.shape_at = (_shape_lookup(data["cues"]) if data.get("cues")
                         else _cues_cache_lookup(self.audio) if self.audio
                         else None)


# ---------------- model ----------------
class CutoutModel:
    """Skeleton + sprites, loaded once, shared by every clip."""
    def __init__(self, config_path, *, part_dir=None, mouth_dir=None,
                 scale=1.0, cache_frames=1, supersample=2,
                 canvas=(CANVAS_W, CANVAS_H)):

        self.cfg_data = _read_json(config_path)
        self.part_dir = part_dir or os.path.dirname(os.path.abspath(config_path))
        self.mouth_dir = mouth_dir or os.path.join(self.part_dir, "mouths")
        self.scale = float(scale)
        self.ss = max(1, int(supersample))
        self.canvas_size = (max(1, round(canvas[0] * self.scale)),
                            max(1, round(canvas[1] * self.scale)))

        self.bones = normalize_nodes(self.cfg_data.get("nodes"))
        self.by_name = {b["name"]: b for b in self.bones}
        self.parts = self._load_parts()
        self.mouth_sets = self._load_mouth_sets()
        self.mouths = (self.mouth_sets[0][1] if self.mouth_sets else {})
        self.order = (self.cfg_data.get("render_order")
                      or [b["name"] for b in self.bones])

        # manual view / crop: rect in *unscaled* source pixels, or None
        self._view = None          # (x, y, w, h) source px
        self.view_rect = None      # scaled output rect
        self.offset = (0, 0)       # scaled (x, y) of the view in full canvas

        # frame cache (0 disables)
        self._cache_limit = max(0, int(cache_frames))
        self._cache = OrderedDict()

    # ---- assets ----
    def _part_image(self, image):
        """Resolve a part image: part_dir first, mouths/ as fallback."""
        return resolve_part_image(image, self.part_dir, self.mouth_dir)

    def _load_parts(self):
        parts = {}
        for bone in self.bones:
            if bone.get("role") == "mouth":
                continue                       # mouths come from mouths/
            cfg = bone.get("part")
            if not cfg or not cfg.get("image"):
                continue
            entry = load_part_entry(cfg, self.part_dir, self.mouth_dir,
                                    bone["name"], _load)
            if entry is not None:
                parts[bone["name"]] = entry
        return parts

    def _load_mouth_sets(self):
        return load_mouth_sets(self.mouth_dir, _load)

    # ---- manual view / crop ----
    def set_view(self, x=None, y=None, w=None, h=None):
        """Set the output region in unscaled source pixels.

        Pass nothing to reset to the full canvas. Tune these by eye until the
        whole animation fits, then keep them.
        """
        if x is None:
            self._view = None
            self.view_rect = None
            self.offset = (0, 0)
            return self
        s = self.scale
        sx, sy = round(x * s), round(y * s)
        sw, sh = max(1, round(w * s)), max(1, round(h * s))
        full = pygame.Rect(0, 0, *self.canvas_size)
        self.view_rect = pygame.Rect(sx, sy, sw, sh).clip(full)
        self._view = (x, y, w, h)
        self.offset = (self.view_rect.x, self.view_rect.y)
        return self

    # ---- clips ----
    def clip(self, rig_path, name=None, fps=24):
        return Clip(self, rig_path, name=name, fps=fps)

    # ---- cache ----
    def clear_cache(self):
        self._cache.clear()

    # ---- on-demand render ----
    def render(self, clip, t, mouth_shape=None):
        key = (clip.name, round(t * clip.fps), mouth_shape)
        if self._cache_limit:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit

        surf = self._render_uncached(clip, t, mouth_shape)

        if self._cache_limit:
            self._cache[key] = surf
            self._cache.move_to_end(key)
            while len(self._cache) > self._cache_limit:
                self._cache.popitem(last=False)
        return surf

    def _render_uncached(self, clip, t, mouth_shape):
        out_w, out_h = self.canvas_size
        big = (out_w * self.ss, out_h * self.ss)
        canvas = pygame.Surface(big, pygame.SRCALPHA)

        world = clip.rig.compute_world(t)

        eff = self.scale * self.ss           # <-- scale * supersample
        if eff != 1.0:
            zm = (eff, 0.0, 0.0, eff, 0.0, 0.0)
            for v in world.values():
                v["M"] = mat_mul(zm, v["M"])

        head = clip.rig.pose("head", t) if "head" in clip.rig.keys else {}
        blink = head.get("blink", 0.0) > 0.5 or blink_at(t)
        mouth_sets = self.mouth_sets

        for name in self.order:
            if name not in world:
                continue
            node = self.by_name.get(name, {})
            role = node.get("role", "")
            pose = clip.rig.pose(name, t)
            mirror = pose.get("mirror", 0.0) > 0.5

            if role == "mouth" or name == "mouth":
                surf = mouth_surface(mouth_sets, pose.get("variant", 0.0),
                                     mouth_shape)
                cfg = node.get("part")
                if surf is not None and cfg:
                    draw_part(canvas, cfg, surf, world[name]["M"], mirror)
                continue

            entry = self.parts.get(name)
            if entry is None:
                continue
            is_eye = role == "eye" or name.startswith("eye")
            surf = part_surface(entry, pose.get("variant", 0.0),
                                is_eye, blink)
            draw_part(canvas, entry["cfg"], surf, world[name]["M"], mirror)

        # smooth down-scale kills the per-part rounding wobble
        if self.ss != 1:
            canvas = pygame.transform.smoothscale(canvas, self.canvas_size)

        if self.view_rect:
            canvas = canvas.subsurface(self.view_rect).copy()
        return canvas

    def _draw_part(self, target, cfg, surf, W, pose_mirror):
        draw_part(target, cfg, surf, W, pose_mirror)


# ---------------- animator ----------------
class Animator:
    """Playhead over one clip; renders a live frame on demand."""

    def __init__(self, model, clip, *, loop=True, speed=1.0):
        self.model = model
        self.clip = clip
        self.loop = loop
        self.speed = speed
        self.t = 0.0
        self.playing = True
        self.mouth_shape = None

    def play_clip(self, clip, *, restart=True):
        self.clip = clip
        if restart:
            self.t = 0.0
        self.playing = True

    def set_mouth(self, shape):
        self.mouth_shape = shape

    def update(self, dt):
        if not self.playing:
            return
        self.t += dt * self.speed
        if self.loop and self.clip.period:
            self.t %= self.clip.period
        elif self.t >= self.clip.period:
            self.t = self.clip.period
            self.playing = False

    def surface(self, mouth_shape=None):
        shape = self.mouth_shape if mouth_shape is None else mouth_shape
        return self.model.render(self.clip, self.t, shape)

    def draw(self, target, pos, anchor="midbottom", mouth_shape=None):
        surf = self.surface(mouth_shape)
        rect = surf.get_rect()
        setattr(rect, anchor, pos)
        target.blit(surf, rect)
        return rect


__all__ = ["Clip", "CutoutModel", "Animator", "KeyRig", "blink_at",
           "blit_similarity", "closed_path", "draw_part", "lin_apply",
           "load_mouth_sets", "load_part_entry", "mat_lin_inv", "mat_mul",
           "mouth_surface", "part_src_to_local", "part_surface",
           "part_variant_paths", "resolve_part_image"]