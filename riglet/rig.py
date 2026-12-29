"""Skeleton definition, rest-pose configuration, and pose sampling."""

import copy
import json
import math

from . import paths
from .cutout_player import (
    POSE_KEYS, POSE_ZERO, KeyRig, blink_at, lin_apply, mat_apply, mat_inv,
    mat_lin_inv, mat_mul, normalize_nodes, sample_pose,
)

# ---------------- keyframe editing ----------------

KEY_SNAP = 1.0 / paths.FPS   # one frame — keys always land on frame boundaries
MIN_HOLD_FRAMES = 2
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


# ---------------- skeleton ----------------

# bone/node: name, parent, rest pos (parent space), rest angle (deg, + =
# clockwise on screen), optional role ("eye"/"mouth") and part (sprite cfg).
# The list is rebuilt in place by apply_rig_config(); order must keep parents
# before children (topological) and also serves as the default draw order.
# The fallback skeleton mirrors the standard rig template proportions
# (riglet/std_rig.py).


def _default_nodes():
    """Fallback skeleton: standard rig template, joints only."""
    from . import std_rig
    return normalize_nodes(std_rig.build_standard_rig(set()))


BONES = _default_nodes()
PAINT_ORDER = [b["name"] for b in BONES]
SELECTABLE = [b["name"] for b in BONES]
BONE_BY_NAME = {b["name"]: b for b in BONES}
BONE_FIELDS = ("x", "y", "a0")
BASE_BONES = copy.deepcopy(BONES)

def _reindex():
    """Rebuild derived lookup structures in place (importers hold refs)."""
    BONE_BY_NAME.clear()
    BONE_BY_NAME.update({b["name"]: b for b in BONES})
    SELECTABLE.clear()
    SELECTABLE.extend(b["name"] for b in BONES)
    PAINT_ORDER.clear()
    PAINT_ORDER.extend(b["name"] for b in BONES)


def apply_rig_config(data):
    """Rebuild BONES from config['nodes'], or legacy defaults+'bones'."""
    global BASE_BONES
    nodes = data.get("nodes") if isinstance(data, dict) else None
    if isinstance(nodes, list):
        BONES.clear()
        BONES.extend(normalize_nodes(nodes))
    else:
        BONES.clear()
        BONES.extend(_default_nodes())
        apply_bone_overrides((data or {}).get("bones", {}))
    _reindex()
    BASE_BONES = copy.deepcopy(BONES)

BONE_COLORS = [
    (230, 90, 90), (90, 170, 230), (120, 210, 120), (230, 200, 90),
    (200, 120, 230), (90, 210, 200), (240, 150, 70), (170, 170, 120),
    (230, 130, 180), (150, 150, 220), (120, 230, 140), (220, 110, 110),
    (140, 140, 230), (230, 220, 120), (110, 200, 200), (200, 160, 90),
]


def reset_model_bones():
    for i, bone in enumerate(BONES):
        if i < len(BASE_BONES):
            bone.clear()
            bone.update(copy.deepcopy(BASE_BONES[i]))


def apply_bone_overrides(overrides):
    """Apply {bone_name: {field: value}} rest-pose overrides in place."""
    for bone in BONES:
        ov = overrides.get(bone["name"], {})
        if not isinstance(ov, dict):
            continue
        for key in BONE_FIELDS:
            if key in ov:
                try:
                    bone[key] = float(ov[key])
                except (TypeError, ValueError):
                    pass


def apply_model_config(path=None):
    """Apply model/config.json (nodes or legacy bones) to BONES."""
    path = path or paths.PART_CONFIG
    try:
        with open(path) as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        data = {}
    apply_rig_config(data)


reset_model_bones()
apply_model_config()


class Rig(KeyRig):
    """Editor-side keyframed skeleton: KeyRig over the BONES global plus
    keyframe editing (ensure/delete)."""

    def __init__(self):
        super().__init__(BONES)

    def ensure_key(self, name, t):
        """Return (key_time, pose) at snapped t, creating it if needed."""
        # quantize to the same frame time seek() produces — do NOT round
        # to decimals: a key stored even 1e-5 after the playhead's frame
        # time falls into the next sampling interval and edits appear dead
        snap = round(t * paths.FPS) / paths.FPS
        if self.period:
            snap %= self.period
        kf = self.keys[name]
        # merge window can contain near-duplicate keys (e.g. legacy
        # 0.05-grid keys next to frame-grid keys); keep the nearest and
        # drop the rest so edits always land on the displayed key
        cands = [(abs(kt - snap), i, kt, kp)
                 for i, (kt, kp) in enumerate(kf)
                 if abs(kt - snap) < KEY_SNAP / 2]
        if cands:
            cands.sort(key=lambda c: c[0])
            _, keep_i, kt, kp = cands[0]
            drop = {i for _, i, _, _ in cands[1:]}
            # normalize the kept key onto the frame grid — heals legacy
            # keys stored at off-grid times (they'd stay invisible to
            # edits otherwise)
            if drop or abs(kt - snap) > 1e-6:
                kept = [(snap if i == keep_i else t_, p_)
                        for i, (t_, p_) in enumerate(kf) if i not in drop]
                kept.sort(key=lambda kv: kv[0])
                self.keys[name] = kept
                self.times[name] = [t_ for t_, _ in kept]
                kt = snap
            return kt, kp
        pose = self.pose(name, snap)
        kf.append((snap, pose))
        kf.sort(key=lambda kp: kp[0])
        self.times[name] = [t_ for t_, _ in kf]
        return snap, pose

    def delete_near(self, name, t, window=0.3):
        kf = self.keys[name]
        best = min(kf, key=lambda kp: abs(kp[0] - t), default=None)
        if best and abs(best[0] - t) <= window and len(kf) > 0:
            kf.remove(best)
            self.times[name] = [t_ for t_, _ in kf]
            return True
        return False


def bone_origin(world, name):
    return mat_apply(world[name]["M"], 0.0, 0.0)


def bone_handle(world, name):
    """Return (joint, rotate_handle) points for a posed bone."""
    bone = BONE_BY_NAME[name]
    m = world[name]["M"]
    ox, oy = bone_origin(world, name)
    ax, ay = m[0], m[2]
    norm = math.hypot(ax, ay) or 1.0
    size = float(bone.get("size", 0.0))
    length = max(30.0, min(64.0, size if size > 0 else 48.0))
    return (ox, oy), (ox + ax / norm * length, oy + ay / norm * length)


def handle_jitter(name):
    """Deterministic pixel offset separating coincident editor handles."""
    h = 2166136261
    for ch in str(name):
        h = ((h ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    ang = (h % 628) / 100.0
    rad = 9.0 + (h % 5) * 2.0
    return (math.cos(ang) * rad, math.sin(ang) * rad)


def coincident_jitter(items, radius):
    """{key: (dx, dy)} pixel offsets for items with a neighbor within
    radius; items are (key, (x, y)) pairs in pixel space."""
    out = {}
    for k, p in items:
        for k2, q in items:
            if k2 != k and math.hypot(p[0] - q[0], p[1] - q[1]) <= radius:
                out[k] = handle_jitter(k)
                break
    return out


def world_parent_matrix(rig, t, bone):
    """World matrix of bone's parent (identity for roots)."""
    if bone["parent"] is None:
        return IDENTITY
    return rig.compute_world(t)[bone["parent"]]["M"]


def pick_bone(pos, world, tol=14.0, joint_order=None, joint_nearest=True,
              jit=None):
    """Pick a bone by joint proximity. jit maps name -> world-unit
    offset (editor handle jitter); defaults to exact joint positions."""
    joints = joint_order or [b["name"] for b in BONES]
    jit = jit or {}
    if joint_nearest:
        best, best_d = None, tol
        for name in joints:
            x, y = bone_origin(world, name)
            ox, oy = jit.get(name, (0.0, 0.0))
            d = math.hypot(pos[0] - x - ox, pos[1] - y - oy)
            if d < best_d:
                best, best_d = name, d
        return best
    for name in joints:
        x, y = bone_origin(world, name)
        ox, oy = jit.get(name, (0.0, 0.0))
        if math.hypot(pos[0] - x - ox, pos[1] - y - oy) <= tol:
            return name
    return None


__all__ = [
    "BASE_BONES", "BONE_BY_NAME", "BONE_COLORS", "BONE_FIELDS", "BONES",
    "IDENTITY", "KEY_SNAP", "MIN_HOLD_FRAMES", "PAINT_ORDER",
    "POSE_KEYS", "POSE_ZERO", "Rig", "SELECTABLE",
    "apply_bone_overrides", "apply_model_config", "apply_rig_config",
    "coincident_jitter", "handle_jitter",
    "blink_at", "bone_handle", "bone_origin", "lin_apply", "mat_apply",
    "mat_inv", "mat_lin_inv", "mat_mul", "pick_bone", "reset_model_bones",
    "sample_pose", "world_parent_matrix",
]
