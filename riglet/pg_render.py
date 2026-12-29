"""Pillow-free pygame rendering shared by the editors and runtime.

Thin adapter over cutout_player: part/mouth loading and per-node draw
selection live there so the editors, exporter, and runtime share one
implementation. This module only supplies the uncached pygame loaders
and the paths.*-based asset locations.
"""

import pygame

from .cutout_player import (draw_part, load_mouth_sets, load_part_entry,
                            mat_mul, mouth_surface, part_src_to_local,
                            part_surface)
from . import paths
from .paths import CANVAS_H, CANVAS_W
from .rig import BONE_BY_NAME, PAINT_ORDER, blink_at

__all__ = [
    "PART_DEFAULTS", "load_mouth_sets_pg", "load_mouths_pg",
    "load_one_part", "load_parts_pg",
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
def _load_surface(path):
    surf = pygame.image.load(path)
    if pygame.display.get_surface() is not None \
            and hasattr(surf, "convert_alpha"):
        surf = surf.convert_alpha()
    return surf


def load_one_part(node):
    """One node's sprite as {"surface", "cfg", ["closed"]}, or None."""
    pcfg = node.get("part")
    if (not node.get("name") or not pcfg or not pcfg.get("image")
            or node.get("role") == "mouth"):
        return None
    return load_part_entry(pcfg, paths.PART_DIR, paths.MOUTH_DIR,
                           node.get("name"), _load_surface)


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


def load_mouth_sets_pg():
    """[(name, {shape: surf})] — see cutout_player.load_mouth_sets."""
    return load_mouth_sets(paths.MOUTH_DIR, _load_surface)


def load_mouths_pg():
    """First mouth set's {shape: surf} — kept for simple callers."""
    sets = load_mouth_sets_pg()
    return sets[0][1] if sets else {}


# ---------------- drawing ----------------
def render_frame(t, rig, mouth_shape, mouths, parts=None, scale=1.0):
    """Render one frame at time t as a pygame Surface (alpha preserved).

    Drop-in for the old PIL render_frame: same signature and drawing order,
    but returns a Surface instead of a PIL Image.
    """
    parts = parts or {}
    # mouths may be a {shape: surf} dict, a list of set dicts, or
    # [(name, dict)] pairs (load_mouth_sets_pg); the mouth node's
    # variant key picks the set
    raw = mouths if isinstance(mouths, (list, tuple)) else [mouths]
    msets = [m[1] if isinstance(m, (list, tuple)) else m for m in raw]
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
            m = mouth_surface(msets, pose.get("variant", 0.0), mouth_shape)
            cfg = node.get("part")
            if m is not None and cfg:
                draw_part(surf, cfg, m, world[name]["M"], mirror)
            continue

        entry = parts.get(name)
        if entry is None:
            continue
        is_eye = role == "eye" or name.startswith("eye")
        s = part_surface(entry, pose.get("variant", 0.0), is_eye, blink)
        draw_part(surf, entry["cfg"], s, world[name]["M"], mirror)

    return surf


# ---------------- aliases matching the old render.py API ----------------
render_frame_pg = render_frame
load_parts = load_parts_pg
load_preview_parts = load_parts_pg
load_mouths = load_mouths_pg
