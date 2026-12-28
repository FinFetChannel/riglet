"""Rhubarb-backed mouth cue loading and lookup helpers."""

import bisect
import json
import os
import subprocess
import tempfile

from . import paths
from .audio import audio_duration
from .paths import FPS
from .tools import tool_path


def rhubarb_path():
    """Configured/PATH rhubarb binary, or None when lip-sync is disabled."""
    return tool_path("rhubarb")

CUE_CACHE_SUFFIX = ".cues.json"
LEAD_FRAMES = 1
REST_SHAPE = "X"


def _rhubarb_input(audio_path):
    """Path rhubarb can decode: wav/ogg pass through, others via ffmpeg.

    Returns (input_path, temp_path_or_None) — caller must delete the temp.
    """
    ext = os.path.splitext(str(audio_path))[1].lower()
    if ext in (".wav", ".ogg"):
        return str(audio_path), None
    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            f"cannot lip-sync '{audio_path}': rhubarb reads wav/ogg only "
            "and ffmpeg was not found to convert it")
    fd, tmp = tempfile.mkstemp(suffix=".wav", prefix="riglet_")
    os.close(fd)
    r = subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-i", str(audio_path),
         "-ar", "16000", "-ac", "1", tmp],
        capture_output=True, text=True)
    if r.returncode != 0 or not os.path.getsize(tmp):
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise RuntimeError(
            f"ffmpeg could not convert '{audio_path}': "
            f"{(r.stderr or '').strip()[-300:]}")
    return tmp, tmp


def get_cues(audio_path):
    """Return [(start_seconds, mouth_shape), ...], using the JSON cache."""
    cache_path = str(audio_path) + CUE_CACHE_SUFFIX
    cues = None
    duration = None

    if os.path.exists(cache_path):
        audio_duration_s = audio_duration(audio_path)
        with open(cache_path) as f:
            cached = json.load(f)
        if (audio_duration_s is not None
                and abs(cached.get("duration", -1)
                        - audio_duration_s) < 0.05):
            print("Using cached audio cues")
            cues = [tuple(c) for c in cached["cues"]]
            duration = cached["duration"]

    if cues is None:
        rhubarb = rhubarb_path()
        if not rhubarb:
            raise FileNotFoundError(
                "rhubarb not found — set its path in the launcher config")
        tmp_out = cache_path + ".tmp"
        rh_input, tmp_audio = _rhubarb_input(audio_path)
        try:
            print(f"Running Rhubarb on {audio_path}...")
            proc = subprocess.run(
                [rhubarb, "-f", "json", "-q", "-o", tmp_out, rh_input],
                capture_output=True, text=True)
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()
                raise RuntimeError(
                    f"rhubarb failed on '{audio_path}': "
                    f"{detail[-300:] or f'exit {proc.returncode}'}")
        finally:
            if tmp_audio:
                try:
                    os.remove(tmp_audio)
                except OSError:
                    pass

        if not os.path.exists(tmp_out):
            candidates = [p for p in os.listdir(".")
                          if p.startswith(os.path.basename(tmp_out))]
            if not candidates:
                raise FileNotFoundError(f"Rhubarb did not produce {tmp_out}")
            tmp_out = candidates[0]

        with open(tmp_out) as f:
            data = json.load(f)

        duration = float(data["metadata"]["duration"])
        cues = [(float(c["start"]), c["value"])
                for c in data["mouthCues"]]
        if not cues or cues[-1][1] != REST_SHAPE:
            cues.append((duration, REST_SHAPE))
        else:
            cues.append((duration + 1e-3, REST_SHAPE))

        with open(cache_path, "w") as f:
            json.dump({"cues": cues, "duration": duration}, f)
        try:
            os.remove(tmp_out)
        except OSError:
            pass

    return cues


def make_shape_lookup(cues):
    """Return shape_at(t), applying the configured lead time."""
    starts = [t for t, _ in cues]
    shapes = [s for _, s in cues]
    lead = LEAD_FRAMES / FPS

    def shape_at(t):
        i = bisect.bisect_right(starts, t + lead) - 1
        if i < 0:
            i = 0
        return shapes[min(i, len(shapes) - 1)]

    return shape_at


__all__ = [
    "CUE_CACHE_SUFFIX", "FPS", "LEAD_FRAMES", "REST_SHAPE",
    "get_cues", "rhubarb_path", "make_shape_lookup",
]
