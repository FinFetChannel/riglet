"""Rig JSON persistence."""

import json
import os

from . import paths
from .rig import Rig


def _resolve_audio(path, audio):
    if os.path.isabs(audio):
        return audio
    rig_dir = os.path.dirname(os.path.abspath(path))
    return os.path.join(rig_dir, audio)


def _display_audio(path, audio):
    try:
        rel = os.path.relpath(audio, paths.PROJECT_DIR)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    return audio


def load_rig(path=None):
    path = path or paths.TIMELINE_FILE
    rig = Rig()
    if not os.path.exists(path):
        return rig, paths.AUDIO_FILE, None
    with open(path) as f:
        data = json.load(f)
    for name, kf in data.get("keyframes", {}).items():
        if name in rig.keys:
            rig.set_keys(name, kf)
    # an audio explicitly set in project.json wins over the 'audio'
    # stored in rig.json (which goes stale when the config changes);
    # rig.json's value is the fallback for standalone rig files
    assets = paths.load_project_json().get("assets", {})
    configured = assets.get("audio") if isinstance(assets, dict) else None
    raw = None
    if configured:
        cand = (configured if os.path.isabs(configured)
                else os.path.join(paths.PROJECT_DIR, configured))
        if os.path.exists(cand):
            raw = cand
    raw = raw or data.get("audio") or paths.AUDIO_FILE
    audio = _resolve_audio(path, raw) if raw else None
    duration = data.get("duration")
    try:
        duration = float(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration = None
    return rig, audio, duration


def save_rig(path, rig, audio, cues=None, duration=None):
    data = {
        "audio": _display_audio(path, audio) if audio else "",
        "keyframes": {
            name: [[round(t, 4), {k: round(v, 4) for k, v in p.items()}]
                   for t, p in rig.keys[name] if rig.keys[name]]
            for name in rig.keys if rig.keys[name]
        },
    }
    if duration is not None:
        data["duration"] = duration
    if cues:
        data["cues"] = [[round(float(t), 4), s] for t, s in cues]
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
    print(f"Saved {path}")


__all__ = ["load_rig", "save_rig"]
