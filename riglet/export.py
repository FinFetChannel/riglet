"""FFmpeg export helpers built on cutout_player (pygame + ffmpeg only)."""

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time

import pygame

from . import paths
from .audio import audio_duration
from .lipsync import REST_SHAPE, get_cues, make_shape_lookup
from .paths import CANVAS_W, FPS
from .tools import tool_path
from .cutout_player import CutoutModel


class ExportAborted(Exception):
    """Raised when the user aborts a render mid-flight."""


def _cue_lookup(audio_path, seconds=None, progress=None, abort=None):
    audio_duration_s = audio_duration(audio_path) or 0.0
    box = {}

    def work():
        try:
            box["cues"] = get_cues(audio_path)
        except Exception as exc:
            box["error"] = exc

    th = threading.Thread(target=work, daemon=True)
    th.start()
    while th.is_alive():
        if abort and abort():
            raise ExportAborted("render aborted")
        if progress:
            progress(-1.0)
        time.sleep(0.05)
    th.join()
    if "error" in box:
        raise box["error"]
    cues = box["cues"]
    if cues:
        # ffprobe may be unavailable — cue end time is a fine fallback
        duration = (min(audio_duration_s, cues[-1][0])
                    if audio_duration_s else cues[-1][0])
    else:
        duration = audio_duration_s
    if seconds is not None:
        duration = min(duration, seconds)
    shape_at = make_shape_lookup(cues) if cues else (lambda t: "X")
    return duration, shape_at


def _silent_lookup(clip, seconds=None):
    duration = max(4.0, (clip.period or 1.0) + 1.0)
    if seconds is not None:
        duration = min(duration, seconds)
    return duration, lambda t: REST_SHAPE


def _project_tag():
    """Filesystem-safe project name for output file/folder names."""
    meta = paths.read_json(
        os.path.join(paths.PROJECT_DIR, "project.json"), {})
    name = meta.get("name") if isinstance(meta, dict) else None
    name = name or os.path.basename(os.path.normpath(paths.PROJECT_DIR))
    name = "".join(c if c not in '\\/:*?"<>|' else "_" for c in name)
    return name.strip() or "project"


def _next_version(out_dir, stem):
    """First unused _vN suffix for stem.* / stem/ names in out_dir."""
    n = 0
    if os.path.isdir(out_dir):
        pat = re.compile(re.escape(stem) + r"_v(\d+)")
        for f in os.listdir(out_dir):
            m = pat.match(f)
            if m:
                n = max(n, int(m.group(1)))
    return n + 1


def export_file_path(tag, ext="webm"):
    """output/<project>_<tag>_vN.<ext> — creates the output dir."""
    out_dir = os.path.join(paths.PROJECT_DIR, "output")
    os.makedirs(out_dir, exist_ok=True)
    stem = f"{_project_tag()}_{tag}"
    n = _next_version(out_dir, stem)
    return os.path.join(out_dir, f"{stem}_v{n}.{ext}")


def export_dir_path(tag):
    """output/<project>_<tag>_vN/ — creates the output dir."""
    out_dir = os.path.join(paths.PROJECT_DIR, "output")
    os.makedirs(out_dir, exist_ok=True)
    stem = f"{_project_tag()}_{tag}"
    n = _next_version(out_dir, stem)
    return os.path.join(out_dir, f"{stem}_v{n}")


def export_animation(data, tag):
    """Write animation JSON to a fresh versioned output path."""
    dst = export_file_path(tag, "json")
    with open(dst, "w") as f:
        json.dump(data, f, indent=2)
    print(f"Done: {dst}")
    return dst


def export_rig_json():
    """Copy the saved timeline to output/<project>_rig_vN.json."""
    dst = export_file_path("rig", "json")
    shutil.copyfile(paths.TIMELINE_FILE, dst)
    print(f"Done: {dst}")
    return dst


def _session(audio_path, width, seconds=None, progress=None, abort=None):
    """Shared export setup: model, clip, duration and mouth lookup."""
    model = CutoutModel(paths.PART_CONFIG, scale=width / CANVAS_W,
                        supersample=2)
    clip = model.clip(paths.TIMELINE_FILE)

    if audio_path:
        try:
            duration, shape_at = _cue_lookup(
                audio_path, seconds, progress, abort)
        except ExportAborted:
            raise
        except Exception as exc:
            print(f"audio '{audio_path}' unusable: {exc}; exporting silent")
            audio_path = None
    if not audio_path:
        duration, shape_at = _silent_lookup(clip, seconds)
    return model, clip, audio_path, duration, shape_at


def _export(audio_path, out, *, width, height, fps, crf, cpu_used,
            audio_bitrate, label, seconds=None, progress=None, abort=None):
    model, clip, audio_path, duration, shape_at = _session(
        audio_path, width, seconds, progress, abort)

    ffmpeg = tool_path("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg not found — set its path in the launcher config")

    total = max(1, int(math.ceil(duration * fps)))

    cmd = [ffmpeg, "-y",
           "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "rgba",
           "-s", f"{width}x{height}", "-r", str(fps), "-i", "-"]
    if audio_path:
        cmd += ["-i", str(audio_path)]
    cmd += ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
            "-auto-alt-ref", "0", "-b:v", "0", "-crf", str(crf),
            "-row-mt", "1", "-deadline", "realtime", "-cpu-used", str(cpu_used)]
    if audio_path:
        cmd += ["-c:a", "libopus", "-b:a", audio_bitrate]
    cmd += ["-shortest", str(out)]

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    aborted = False
    try:
        for n in range(total):
            if abort and abort():
                aborted = True
                break
            t = n / fps
            surf = model.render(clip, t, shape_at(t))
            proc.stdin.write(pygame.image.tobytes(surf, "RGBA"))

            frac = (n + 1) / total
            if progress:
                progress(frac)
            elif int(frac * 20) != int(n / total * 20):
                print(f"\r{label} {int(frac * 100)}% ", end="", flush=True)
    finally:
        if aborted:
            proc.kill()
        try:
            proc.stdin.close()
        except OSError:
            pass
        code = proc.wait()

    if aborted:
        try:
            os.remove(out)
        except OSError:
            pass
        raise ExportAborted("render aborted")
    if code != 0:
        raise RuntimeError("FFmpeg failed")
    print(f"\rDone: {out}")


def export_video(audio_path=None, out=None,
                 progress=None, width=CANVAS_W, height=CANVAS_W, fps=FPS,
                 crf=30, cpu_used=4, audio_bitrate="192k", abort=None):
    """Render the timeline to WebM (VP9 video + Opus audio)."""
    _export(audio_path, out or export_file_path("webm"),
            width=width, height=height, fps=fps, crf=crf,
            cpu_used=cpu_used, audio_bitrate=audio_bitrate,
            label="Export", progress=progress, abort=abort)


def export_preview(audio_path=None, out=None,
                   seconds=None, progress=None, abort=None):
    """Fast low-res check render for previewing timing/pose."""
    _export(audio_path, out or export_file_path("prev"),
            width=400, height=400, fps=12, crf=35, cpu_used=8,
            audio_bitrate="96k", label="Preview", seconds=seconds,
            progress=progress, abort=abort)


def export_png_sequence(audio_path=None, out_dir=None,
                        width=CANVAS_W, fps=FPS, seconds=None,
                        progress=None, abort=None):
    """Render frames to PNG files — no ffmpeg needed."""
    model, clip, _, duration, shape_at = _session(
        audio_path, width, seconds, progress, abort)
    out_dir = out_dir or os.path.join(paths.PROJECT_DIR, "cutout_frames")
    os.makedirs(out_dir, exist_ok=True)
    total = max(1, int(math.ceil(duration * fps)))
    for n in range(total):
        if abort and abort():
            raise ExportAborted("render aborted")
        t = n / fps
        surf = model.render(clip, t, shape_at(t))
        pygame.image.save(
            surf, os.path.join(out_dir, f"frame_{n + 1:04d}.png"))
        frac = (n + 1) / total
        if progress:
            progress(frac)
        elif int(frac * 20) != int(n / total * 20):
            print(f"\rFrames {int(frac * 100)}% ", end="", flush=True)
    print(f"\rDone: {out_dir} ({total} frames)")


__all__ = ["ExportAborted", "export_animation", "export_dir_path",
           "export_file_path", "export_png_sequence", "export_preview",
           "export_rig_json", "export_video"]