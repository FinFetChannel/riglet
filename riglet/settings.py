"""App-level settings persisted in settings.json next to the code.

Separate from project.json (per-project assets) and projects.json (the
project registry): this holds user preferences like external tool paths.
"""

import json
import os

from .paths import APP_ROOT

SETTINGS_FILE = os.path.join(APP_ROOT, "settings.json")


def load_settings():
    try:
        with open(SETTINGS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_settings(data):
    with open(SETTINGS_FILE, "w") as f:
        json.dump(data, f, indent=2)


def get_setting(key, default=None):
    return load_settings().get(key, default)


def set_setting(key, value):
    """Set a setting; None removes it (back to default/auto)."""
    data = load_settings()
    if value is None:
        data.pop(key, None)
    else:
        data[key] = value
    save_settings(data)


__all__ = [
    "SETTINGS_FILE", "get_setting", "load_settings", "save_settings",
    "set_setting",
]
