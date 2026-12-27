"""External tool (ffmpeg/ffprobe/rhubarb) resolution and validation.

Resolution order: settings.json override -> PATH lookup -> None.
Validation runs the tool's version flag and checks it names itself, so a
wrong binary picked in the config screen is caught early.
"""

import os
import shutil
import subprocess

from .settings import get_setting

_VERSION_FLAGS = {"rhubarb": "--version"}


def tool_path(name):
    """Configured path for a tool, else PATH lookup, else None."""
    return get_setting(name) or shutil.which(name)


def tool_status(name, path):
    """'ok' | 'invalid' | 'missing' for a candidate tool binary.

    ``path`` is used literally — callers resolve settings/PATH themselves,
    so None means "nothing found" (missing), never a re-resolve.
    """
    if not path:
        return "missing"
    if not os.path.isfile(path):
        return "invalid"
    try:
        r = subprocess.run(
            [path, _VERSION_FLAGS.get(name, "-version")],
            capture_output=True, timeout=10)
        out = r.stdout.lower()
        return "ok" if r.returncode == 0 and name.encode() in out \
            else "invalid"
    except (OSError, subprocess.SubprocessError):
        return "invalid"


__all__ = ["tool_path", "tool_status"]
