"""Pillow-free pygame rendering shared by the editors and runtime.

Provides pygame part/mouth loaders and a render_frame() that returns a
pygame Surface (drop-in for the old PIL render_frame). Node-role based:
mouth nodes draw from the viseme set, eye nodes swap to their closed sprite,
everything else draws its part. Uses cutout_player for the transform math so
the editors, exporter, and runtime share one implementation.
"""

import os

import pygame

from .cutout_player import (blit_similarity, mat_mul, part_src_to_local,
                            part_variant_paths)
from . import paths
from .paths import CANVAS_H, CANVAS_W
from .rig import BONE_BY_NAME, PAINT_ORDER, blink_at

__all__ = [
    "PART_DEFAULTS", "load_mouths_pg", "load_one_part", "load_parts_pg",
    "part_src_to_local", "render_frame", "render_frame_pg",
    # aliases matching the old render.py names
    "load_mouths", "load_parts", "load_preview_parts",
]


# ---------------- default part / face config (data only) ----------------
PART_DEFAULTS = {
    "torso": dict(image="torso.png", pivot=[124, 380], scale=0.55,
                  angle=0.0, mirror=False, limb=False),
    "head":  dict(image="head.png",  pivot=[69, 88],  scale=0.90,
                  angle=0.0, mirror=False, limb=False, draw_eyes=False),
    "armL":  dict(image="upper_arm.png", pivot=[12, 8], scale=0.36,
                  angle=50.0, mirror=False, limb=True),
    "foreL": dict(image="lower_arm.png", pivot=[19, 2], scale=0.474,
                  angle=0.0, mirror=False, limb=True),
    "handL": dict(image="hand.png",      pivot=[28, 0], scale=0.38,
                  angle=24.0, mirror=False, limb=True),
    "armR":  dict(image="upper_arm.png", pivot=[12, 8], scale=0.36,
                  angle=-50.0, mirror=True,  limb=True),
    "foreR": dict(image="lower_arm.png", pivot=[19, 2], scale=0.474,
                  angle=0.0, mirror=True,  limb=True),
    "handR": dict(image="hand.png",      pivot=[28, 0], scale=0.38,
                  angle=-24.0, mirror=True,  limb=True),
    "legL":  dict(image="upper_leg.png", pivot=[44, 0], scale=0.243,
                  angle=7.0, mirror=False, limb=True),
    "shinL": dict(image="lower_leg_and_foot.png", pivot=[38, 0], scale=0.224,
                  angle=0.0, mirror=False, limb=True),
    "legR":  dict(image="upper_leg.png", pivot=[44, 0], scale=0.243,
                  angle=-7.0, mirror=True,  limb=True),
    "shinR": dict(image="lower_leg_and_foot.png", pivot=[38, 0], scale=0.224,
                  angle=0.0, mirror=True,  limb=True),
}

# ---------------- asset loading (pygame surfaces) ----------------
def _part_image(image):
    """Resolve a part image: PART_DIR first, MOUTH_DIR as fallback."""
    path = os.path.join(paths.PART_DIR, image)
    if os.path.exists(path):
        return paths.PART_DIR, path
    alt = os.path.join(paths.MOUTH_DIR, image)
    if os.path.exists(alt):
        return paths.MOUTH_DIR, alt
    return paths.PART_DIR, path


def _load_surface(path):
    surf = pygame.image.load(path)
    if pygame.display.get_surface() is not None \
            and hasattr(surf, "convert_alpha"):
        surf = surf.convert_alpha()
    return surf


def _closed_path(image, base):
    stem, ext = os.path.splitext(image)
    for cand in (stem.replace("open", "closed", 1), stem + "_closed"):
        p = os.path.join(base, cand + ext)
        if os.path.exists(p):
            return p
    return None


def load_one_part(node):
    """One node's sprite as {"surface", "cfg", ["closed"]}, or None."""
    pcfg = node.get("part")
    if (not node.get("name") or not pcfg or not pcfg.get("image")
            or node.get("role") == "mouth"):
        return None
    base, path = _part_image(pcfg["image"])
    if not os.path.exists(path):
        return None
    entry = {"surface": _load_surface(path), "cfg": pcfg}
    closed = _closed_path(pcfg["image"], base)
    if closed:
        entry["closed"] = _load_surface(closed)
    variants = []
    for label, vpath in part_variant_paths(pcfg["image"], base,
                                          node.get("name")):
        try:
            variants.append((label, _load_surface(vpath)))
        except pygame.error:
            continue
    if variants:
        entry["variants"] = variants
    return entry


def load_parts_pg(cfg=None):
    """Load every visible node sprite. Adds parts["__order__"] draw order."""
    if cfg is None:
        from .paths import read_json
        cfg = read_json(paths.PART_CONFIG, {})
    parts = {}
    nodes = cfg.get("nodes", []) or []
    for node in nodes:
        entry = load_one_part(node)
        if entry is not None:
            parts[node["name"]] = entry
    order = cfg.get("render_order")
    if not isinstance(order, list) or not order:
        order = [n.get("name") for n in nodes if n.get("name")]
    parts["__order__"] = list(order)
    return parts


def load_mouths_pg():
    """All viseme PNGs in mouths/ — flat, or legacy mouths/<set>/."""
    d = paths.MOUTH_DIR
    if not os.path.isdir(d):
        return {}
    files = [f for f in sorted(os.listdir(d)) if f.endswith(".png")]
    if not files:
        for sub in sorted(os.listdir(d)):
            sd = os.path.join(d, sub)
            if os.path.isdir(sd):
                files = [f for f in sorted(os.listdir(sd))
                         if f.endswith(".png")]
                if files:
                    d = sd
                    break
    return {fn[:-4]: _load_surface(os.path.join(d, fn)) for fn in files}


# ---------------- drawing ----------------
def draw_part_pg(target, cfg, surf, world_m, pose_mirror):
    px, py = cfg.get("pivot", [0, 0])
    if bool(cfg.get("mirror")) != bool(pose_mirror):
        surf = pygame.transform.flip(surf, True, False)
        px = surf.get_width() - px
    local = part_src_to_local(dict(cfg, mirror=False, pivot=[px, py]))
    blit_similarity(target, surf, mat_mul(world_m, local), (px, py))


def render_frame(t, rig, mouth_shape, mouths, parts=None, scale=1.0):
    """Render one frame at time t as a pygame Surface (alpha preserved).

    Drop-in for the old PIL render_frame: same signature and drawing order,
    but returns a Surface instead of a PIL Image.
    """
    parts = parts or {}
    scale = float(scale)
    w = max(1, round(CANVAS_W * scale))
    h = max(1, round(CANVAS_H * scale))
    surf = pygame.Surface((w, h), pygame.SRCALPHA)

    world = rig.compute_world(t)
    if abs(scale - 1.0) > 1e-6:
        zm = (scale, 0.0, 0.0, scale, 0.0, 0.0)
        for v in world.values():
            v["M"] = mat_mul(zm, v["M"])

    head = rig.pose("head", t) if "head" in getattr(rig, "keys", {}) else {}
    blink = head.get("blink", 0.0) > 0.5 or blink_at(t)
    order = parts.get("__order__") or PAINT_ORDER

    for name in order:
        if name not in world:
            continue
        node = BONE_BY_NAME.get(name, {})
        role = node.get("role", "")
        pose = rig.pose(name, t)
        mirror = pose.get("mirror", 0.0) > 0.5

        if role == "mouth" or name == "mouth":
            m = mouths.get(mouth_shape) if mouth_shape else None
            cfg = node.get("part")
            if m is not None and cfg:
                draw_part_pg(surf, cfg, m, world[name]["M"], mirror)
            continue

        entry = parts.get(name)
        if entry is None:
            continue
        s = entry["surface"]
        vi = max(0, int(pose.get("variant", 0.0) + 0.5))
        if vi > 0 and entry.get("variants"):
            s = entry["variants"][min(vi, len(entry["variants"])) - 1][1]
        elif (role == "eye" or name.startswith("eye")) and blink \
                and "closed" in entry:
            s = entry["closed"]
        draw_part_pg(surf, entry["cfg"], s, world[name]["M"], mirror)

    return surf


# ---------------- aliases matching the old render.py API ----------------
render_frame_pg = render_frame
load_parts = load_parts_pg
load_preview_parts = load_parts_pg
load_mouths = load_mouths_pg