"""Cycle-slot storage and key tiling for the timeline editor.

cycles.json maps slot indices to either a live preset reference
{"preset": "walk"} — regenerated from presets.py on every use — or a baked
custom cycle {"name", "period", "keys"} where keys are
{bone: [[t, pose], ...]} covering one loop [0, period). Slots 0-8 are bound
to the timeline number keys 1-9; higher slots are only reachable through
the insert-cycle overlay and the cycles editor.
"""

import json
import os

from .paths import APP_ROOT, FPS
from .rig import POSE_KEYS, POSE_ZERO

CYCLES_FILE = os.path.join(APP_ROOT, "cycles.json")
N_SLOTS = 24


def load_slots():
    """Return {slot_index: entry} for assigned slots only."""
    if not os.path.exists(CYCLES_FILE):
        return {}
    with open(CYCLES_FILE) as f:
        data = json.load(f)
    slots = {}
    for key, entry in data.get("slots", {}).items():
        try:
            slots[int(key)] = entry
        except (TypeError, ValueError):
            continue
    return slots


def save_slots(slots):
    data = {"slots": {str(i): e for i, e in sorted(slots.items())}}
    with open(CYCLES_FILE, "w") as f:
        json.dump(data, f, indent=2)
    print(f"Saved {CYCLES_FILE}")


def _norm_pose(p):
    return {k: float(p.get(k, POSE_ZERO[k])) for k in POSE_KEYS}


def normalize_keys(keys, period):
    """Keep keys inside [0, period), full pose dicts, sorted, deduped."""
    out = {}
    for bone, kfs in keys.items():
        by_t = {}
        for t, p in kfs:
            tt = round(float(t) * FPS) / FPS
            if -1e-4 <= tt < period - 1e-4:
                by_t[max(tt, 0.0)] = _norm_pose(p)
        out[bone] = sorted(by_t.items())
    return out


def preset_cycle(name, presets):
    """Resolve a preset name to (display_name, period, normalized keys)."""
    for pname, fn, period in presets:
        if pname == name:
            keys = fn(period)
            return pname, period, normalize_keys(keys, period)
    return None


def entry_cycle(entry, presets):
    """Resolve a slot entry to (name, period, keys) or None."""
    if "preset" in entry:
        return preset_cycle(entry["preset"], presets)
    period = float(entry.get("period", 1.0))
    keys = {b: [tuple(k) for k in v]
            for b, v in entry.get("keys", {}).items()}
    return entry.get("name", "custom"), period, normalize_keys(keys, period)


def tile_cycle(cycle, t0, span):
    """Repeat a (name, period, keys) cycle over [t0, t0 + span]."""
    _, period, keys = cycle
    out = {}
    reps = int(span / period) + 2
    for rep in range(reps):
        base = t0 + rep * period
        for bone, kfs in keys.items():
            for t, p in kfs:
                tt = round((base + t) * FPS) / FPS
                if t0 - 1e-4 <= tt <= t0 + span + 1e-4:
                    out.setdefault(bone, []).append((tt, dict(p)))
    for bone in out:
        out[bone].sort(key=lambda kp: kp[0])
    return out


__all__ = [
    "CYCLES_FILE", "N_SLOTS", "entry_cycle", "load_slots", "normalize_keys",
    "preset_cycle", "save_slots", "tile_cycle",
]
