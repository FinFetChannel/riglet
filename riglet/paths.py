"""Project paths and shared asset locations.

Two roots exist:

- ``APP_ROOT`` — where the code lives. App-level resources such as
  the project registry live here and never change.
- ``PROJECT_DIR`` — the currently open project folder. All asset paths
  (``PART_DIR``, ``MOUTH_DIR``, ``TIMELINE_FILE``, outputs, ...) are derived
  from it and rebound by ``set_project()``.

A project folder may contain ``project.json``::

    {"name": "cartoon",
     "assets": {"model": "model", "audio": "voice.ogg"}}

Asset values are paths relative to the project folder, or absolute paths to
external asset locations. Missing keys fall back to the defaults
``model/`` and ``voice.ogg`` inside the project folder. Mouth sprites live
in ``model/mouths/`` and are detected automatically; a legacy
``assets.mouths`` entry is still honored for older projects.
"""

import json
import os

APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PROJECT_DIR = APP_ROOT
PART_DIR = os.path.join(PROJECT_DIR, "model")
PART_CONFIG = os.path.join(PART_DIR, "config.json")
MOUTH_DIR = os.path.join(PROJECT_DIR, "mouths")
AUDIO_FILE = os.path.join(PROJECT_DIR, "voice.ogg")
TIMELINE_FILE = os.path.join(PROJECT_DIR, "rig.json")
OUTPUT_FILE = os.path.join(PROJECT_DIR, "cutout.webm")
PREVIEW_OUTPUT_FILE = os.path.join(PROJECT_DIR, "cutout_preview.webm")
PROJECTS_FILE = os.path.join(APP_ROOT, "projects.json")

CANVAS_W = 800
CANVAS_H = 800
FPS = 24


def read_json(path, default=None):
    """Read a JSON object, returning default when the file is absent."""
    if not os.path.exists(path):
        return {} if default is None else default
    with open(path) as f:
        return json.load(f)


def _resolve_asset(value, default):
    """Resolve a project.json asset path against the project folder."""
    if not value:
        value = default
    if os.path.isabs(value):
        return value
    return os.path.join(PROJECT_DIR, value)


def project_json_path():
    return os.path.join(PROJECT_DIR, "project.json")


def load_project_json():
    return read_json(project_json_path(), {})


def save_project_json(data):
    with open(project_json_path(), "w") as f:
        json.dump(data, f, indent=2)


def project_title():
    """Display name of the current project: project.json 'name' or folder."""
    meta = load_project_json()
    name = meta.get("name") if isinstance(meta, dict) else None
    return name or os.path.basename(os.path.normpath(PROJECT_DIR))


def set_project(path):
    """Switch the active project folder and rebind all asset paths."""
    global PROJECT_DIR, PART_DIR, PART_CONFIG, MOUTH_DIR, AUDIO_FILE
    global TIMELINE_FILE, OUTPUT_FILE, PREVIEW_OUTPUT_FILE
    PROJECT_DIR = os.path.abspath(path)
    meta = load_project_json()
    assets = meta.get("assets", {}) if isinstance(meta, dict) else {}
    PART_DIR = _resolve_asset(assets.get("model"), "model")
    # mouths live inside the model folder; a legacy project-level or
    # configured mouths dir is used only when model/mouths is absent
    mouths = os.path.join(PART_DIR, "mouths")
    legacy = _resolve_asset(assets.get("mouths"), "mouths")
    MOUTH_DIR = mouths if (os.path.isdir(mouths)
                           or not os.path.isdir(legacy)) else legacy
    PART_CONFIG = os.path.join(PART_DIR, "config.json")
    AUDIO_FILE = _resolve_asset(assets.get("audio"), "voice.ogg")
    TIMELINE_FILE = os.path.join(PROJECT_DIR, "rig.json")
    OUTPUT_FILE = os.path.join(PROJECT_DIR, "cutout.webm")
    PREVIEW_OUTPUT_FILE = os.path.join(PROJECT_DIR, "cutout_preview.webm")


__all__ = [
    "AUDIO_FILE", "APP_ROOT", "CANVAS_H", "CANVAS_W", "FPS", "MOUTH_DIR",
    "OUTPUT_FILE", "PART_CONFIG", "PART_DIR", "PREVIEW_OUTPUT_FILE",
    "PROJECTS_FILE", "PROJECT_DIR", "TIMELINE_FILE",
    "load_project_json", "project_json_path", "project_title", "read_json",
    "save_project_json", "set_project",
]
