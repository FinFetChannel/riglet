"""Model configuration loading and normalization."""

import copy
import json
import os

from . import paths
from .paths import read_json
from .rig import BONES, BONE_FIELDS, PAINT_ORDER
from .pg_render import PART_DEFAULTS


def load_config(path=None):
    """Load model config with every editable field normalized."""
    data = read_json(path or paths.PART_CONFIG, {})
    data.setdefault("render_order", [])
    nodes = data.get("nodes")
    has_nodes = isinstance(nodes, list)
    if not has_nodes:
        data.setdefault("render_order", list(PAINT_ORDER))
    # legacy sections always exist so editors indexing them can't KeyError;
    # they are ignored on save/apply when "nodes" is present
    data.setdefault("bones", {})
    data.setdefault("parts", {})
    if not has_nodes:
        for bone in BONES:
            entry = data["bones"].setdefault(bone["name"], {})
            for key in BONE_FIELDS:
                entry.setdefault(key, bone[key])
        for name, default in PART_DEFAULTS.items():
            entry = data["parts"].setdefault(name, {})
            for key, value in default.items():
                entry.setdefault(key, value)
    return data


def save_config(cfg, path=None):
    path = path or paths.PART_CONFIG
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    out = {
        "render_order": list(cfg.get("render_order", [])),
    }
    nodes = cfg.get("nodes")
    if isinstance(nodes, list):
        out["nodes"] = copy.deepcopy(nodes)
    else:
        out["bones"] = {}
        out["parts"] = {}
        for bone in BONES:
            ov = cfg.get("bones", {}).get(bone["name"], {})
            out["bones"][bone["name"]] = {
                key: ov.get(key, bone[key]) for key in BONE_FIELDS
            }
        for name in PART_DEFAULTS:
            if name in cfg.get("parts", {}):
                out["parts"][name] = copy.deepcopy(cfg["parts"][name])
    with open(path, "w") as f:
        json.dump(out, f, indent=2)


__all__ = [
    "load_config", "save_config",
]
