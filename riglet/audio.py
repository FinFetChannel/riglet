"""Audio file discovery and selection for timelines.

Supported formats are whatever ffmpeg/pygame can decode; the
extension list below is a pragmatic superset (wav, mp3, ogg, flac, aiff).
"""

import os
import subprocess

from . import paths
from .tools import tool_path

AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".aif", ".aiff")


def audio_duration(path):
    """Duration in seconds via ffprobe, or None if it can't be read."""
    ffprobe = tool_path("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)],
            capture_output=True, text=True, check=True).stdout.strip()
        return float(out)
    except (subprocess.CalledProcessError, ValueError, OSError):
        return None


def find_audio_files(directory=None):
    """Supported audio filenames directly inside directory, sorted."""
    directory = directory or paths.PROJECT_DIR
    try:
        return sorted(
            f for f in os.listdir(directory)
            if os.path.splitext(f)[1].lower() in AUDIO_EXTS)
    except OSError:
        return []


def resolve_audio(preferred, directory=None):
    """Pick the timeline audio file.

    preferred is the path stored in rig.json (may be missing or empty).
    Returns (path, candidates):

    - path set, candidates []  -> use it
    - path None, candidates [] -> silent (no audio found)
    - path None, candidates N  -> ambiguous, caller should prompt
    """
    directory = directory or paths.PROJECT_DIR
    if preferred and os.path.exists(preferred):
        return preferred, []
    cands = [os.path.join(directory, f)
             for f in find_audio_files(directory)
             if os.path.isfile(os.path.join(directory, f))]
    if len(cands) == 1:
        return cands[0], []
    return None, cands


__all__ = ["AUDIO_EXTS", "audio_duration", "find_audio_files",
           "resolve_audio"]
