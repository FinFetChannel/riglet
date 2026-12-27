"""Rhubarb-backed mouth cue loading and lookup helpers."""

import bisect
import json
import os
import subprocess

from . import paths
from .audio import audio_duration
from .paths import FPS
from .tools import tool_path


def rhubarb_path():
    """Configured/PATH rhubarb binary, or None when lip-sync is disabled."""
    return tool_path("rhubarb")

CUE_CACHE_SUFFIX = ".cues.json"
TSV_SUFFIX = ".tsv"
LEAD_FRAMES = 1
REST_SHAPE = "X"


def get_cues(audio_path):
    """Return [(start_seconds, mouth_shape), ...], using the JSON cache."""
    cache_path = str(audio_path) + CUE_CACHE_SUFFIX
    tsv_path = str(audio_path) + TSV_SUFFIX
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
        print(f"Running Rhubarb on {audio_path}...")
        subprocess.run([rhubarb, "-f", "json", "-q", "-o", tmp_out,
                        str(audio_path)], capture_output=True, text=True)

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

    write_tsv(cues, duration, tsv_path)
    return cues


def write_tsv(cues, duration, path):
    """Write time/shape rows for external tools such as Synfig."""
    del duration  # Kept for compatibility with the original helper signature.
    with open(path, "w") as f:
        for start, shape in cues:
            f.write(f"{start:.3f}\t{shape}\n")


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
    "TSV_SUFFIX", "get_cues", "rhubarb_path", "make_shape_lookup",
    "write_tsv",
]
