"""Skeleton definition, rest-pose configuration, and pose sampling."""

import copy
import json
import math

from . import paths
from .cutout_player import (
    POSE_KEYS, POSE_ZERO, blink_at, lin_apply, mat_apply, mat_inv,
    mat_lin_inv, mat_mul, normalize_nodes, sample_pose,
)

# ---------------- keyframe editing ----------------

KEY_SNAP = 0.05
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


class Rig:
    """Keyframed skeleton: name -> sorted [(t, pose)] plus lookup index."""

    def __init__(self):
        self.keys = {b["name"]: [] for b in BONES}
        self.times = {b["name"]: [] for b in BONES}
        self.period = None  # loop length; None = linear timeline

    def set_keys(self, name, kf):
        if name not in self.keys:
            return
        kf = sorted(((float(t), {k: float(p.get(k, POSE_ZERO[k]))
                                 for k in POSE_KEYS})
                     for t, p in kf), key=lambda kp: kp[0])
        self.keys[name] = kf
        self.times[name] = [t for t, _ in kf]

    def pose(self, name, t):
        poses = [p for _, p in self.keys[name]]
        return sample_pose(self.times[name], poses, t, period=self.period)

    def ensure_key(self, name, t):
        """Return (key_time, pose) at snapped t, creating it if needed."""
        snap = round(t / KEY_SNAP) * KEY_SNAP
        snap = round(snap, 4)
        if self.period:
            snap %= self.period
        kf = self.keys[name]
        for kt, kp in kf:
            if abs(kt - snap) < KEY_SNAP / 2:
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

    def compute_world(self, t):
        """name -> {"M": affine, "angle": deg} for time t."""
        world = {}
        for b in BONES:
            pose = self.pose(b["name"], t)
            th = math.radians(b["a0"] + pose["angle"])
            s = pose["scale"]
            c, sn = math.cos(th), math.sin(th)
            local = (c * s, -sn * s, sn * s, c * s,
                     b["x"] + pose["dx"], b["y"] + pose["dy"])
            pm = world.get(b["parent"]) if b["parent"] else None
            m = mat_mul(pm["M"], local) if pm else local
            angle = (pm["angle"] if pm else 0.0) + b["a0"] + pose["angle"]
            world[b["name"]] = {"M": m, "angle": angle}
        return world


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


def world_parent_matrix(rig, t, bone):
    """World matrix of bone's parent (identity for roots)."""
    if bone["parent"] is None:
        return IDENTITY
    return rig.compute_world(t)[bone["parent"]]["M"]


def pick_bone(pos, world, tol=14.0, joint_order=None, joint_nearest=True):
    """Pick a bone by joint proximity."""
    joints = joint_order or [b["name"] for b in BONES]
    if joint_nearest:
        best, best_d = None, tol
        for name in joints:
            x, y = bone_origin(world, name)
            d = math.hypot(pos[0] - x, pos[1] - y)
            if d < best_d:
                best, best_d = name, d
        return best
    for name in joints:
        x, y = bone_origin(world, name)
        if math.hypot(pos[0] - x, pos[1] - y) <= tol:
            return name
    return None


__all__ = [
    "BASE_BONES", "BONE_BY_NAME", "BONE_COLORS", "BONE_FIELDS", "BONES",
    "IDENTITY", "KEY_SNAP", "MIN_HOLD_FRAMES", "PAINT_ORDER",
    "POSE_KEYS", "POSE_ZERO", "Rig", "SELECTABLE",
    "apply_bone_overrides", "apply_model_config", "apply_rig_config",
    "blink_at", "bone_handle", "bone_origin", "lin_apply", "mat_apply",
    "mat_inv", "mat_lin_inv", "mat_mul", "pick_bone", "reset_model_bones",
    "sample_pose", "world_parent_matrix",
]
