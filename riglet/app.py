"""Command-line entry point: project launcher, rig editor, exporter."""

import argparse
import os

from . import paths
from .audio import resolve_audio
from .export import export_video
from .launcher import run_launcher, touch_project
from .paths import APP_ROOT
from .rig import apply_model_config, reset_model_bones
from .timeline import load_rig
from .timeline_editor import run_editor


def run_rig_editor(screen=None):
    from .rig_editor import run_rig_editor as _run
    return _run(screen)


def _open_project(path):
    """Switch project context and reload the skeleton from its config."""
    touch_project(path)
    paths.set_project(path)
    reset_model_bones()
    apply_model_config()


def _launcher_loop():
    """Project picker -> editor -> back to picker, until quit."""
    while True:
        proj = run_launcher()
        if proj is None:
            return
        _open_project(proj)
        run_editor()


def main():
    parser = argparse.ArgumentParser(
        description="Cutout-animation rig editor and exporter")
    parser.add_argument("--export", metavar="TIMELINE",
                        help="render from rig JSON")
    parser.add_argument("--rig", action="store_true",
                        help="open the rig assembly editor")
    parser.add_argument("--project", metavar="DIR",
                        help="project folder (default: app root)")
    parser.add_argument("out", nargs="?", default=None,
                        help="output file for --export")
    args = parser.parse_args()

    if args.project:
        _open_project(args.project)
    elif args.export:
        # the project is the folder containing the timeline
        _open_project(os.path.dirname(os.path.abspath(args.export)))

    if args.export:
        _, audio, _ = load_rig(args.export)
        audio, cands = resolve_audio(audio)
        if audio is None and cands:
            print("multiple audio files found; using "
                  f"{cands[0]} (others: {', '.join(cands[1:])})")
            audio = cands[0]
        export_video(audio, args.out or paths.OUTPUT_FILE)
    elif args.rig:
        if not args.project:
            _open_project(APP_ROOT)
        run_rig_editor()
    elif args.project:
        run_editor()
    else:
        _launcher_loop()


if __name__ == "__main__":
    main()


__all__ = ["main", "run_rig_editor"]
