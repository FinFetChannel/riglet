# riglet

Cutout-animation rig editor and pygame runtime. Build a character from PNG
parts, pose it on a timeline (IK, mirror, part swaps, lip-sync, cycles),
then render video/PNG sequences or export rig JSON for your game — all with
pygame + ffmpeg, no engine required.

**[Play the web demo on itch.io](https://funfet.itch.io/riglet-demo)** —
a paper-doll puppet with 5 clips including auto lip-sync, built with
`cutout_player` from `game_test_model_sample/`.

## Install

```sh
pip install riglet     # PyPI
```

For development on this repo:

```sh
pip install -e .       # or: pip install -r requirements.txt
```

Python 3.9+. The only Python dependency is `pygame-ce` (pygame 2.x API).

## External tools (optional but recommended)

riglet auto-detects these on `PATH`; anything missing can be pointed at a
custom binary in the launcher **config [C]** screen (changes are staged —
confirm with `ok [ENTER]`, discard with `cancel [ESC]`):

| tool      | needed for                                  |
|-----------|---------------------------------------------|
| ffmpeg    | webm video export                           |
| ffprobe   | audio duration / export length              |
| rhubarb   | lip-sync mouth shapes from an audio file    |

Without ffmpeg/ffprobe, PNG-sequence export still works. Without rhubarb,
animation runs silent (rest mouth shape).

## Run

```sh
riglet                  # or: python -m riglet   (or: python main.py)
```

The launcher lists recent projects (max 5, least-recently-used evicted).
Double-click a project to open it straight in the editor, or `edit project`
to pick model/audio assets first. `open project folder…` registers an
existing folder.

## Workflow

1. **Project** — a folder with `project.json` (assets) + `rig.json`
   (timeline). Create one from the launcher or point at an existing folder.
2. **Model** — `config.json` node tree + PNGs. See `model/README.md` for
   the art/filename conventions (sided parts, eyes, mouths, variants).
   Assemble or edit it with `rig [R]`.
3. **Timeline** — keyframe poses per bone: drag to IK-pose, `H/I/G/B` or the
   handle-mode button for rot/ik/move/scale, `M` mirror, `V` part swap,
   `,`/`.` jump between keys, `S-TAB`/`TAB` switch bones.
4. **Cycles** — record loops in cycle mode, assign them to slots in the
   cycles editor (`N`), then insert them into the timeline with
   `insert cycle…` or keys `1-9`.
5. **Render** — `render… [ENTER]` offers presets (preview/webm/webm HQ/PNG
   seq/PNG HQ) plus rig/cycle JSON exports for games. Everything lands in
   `<project>/output/` as `<project>_<preset>_vN` — nothing overwrites.
   `ESC` aborts a render mid-flight. `export json [J]` dumps the current
   timeline (or cycle) as game-ready JSON.

## Using riglet in a game

`riglet.cutout_player` is self-contained (pygame + stdlib only):

```python
from riglet.cutout_player import CutoutModel, Animator

model = CutoutModel("path/to/model/config.json", scale=1.0)
idle  = model.clip("clips/idle_rig_v1.json", name="idle")
anim  = Animator(model, idle)

anim.update(dt)                 # seconds
anim.draw(screen, pos=(400, 560))
anim.set_mouth("X")             # viseme shape, if lip-syncing
```

Exported `*_rig_vN.json` / `*_cycle_*_vN.json` files load directly via
`model.clip()` — keyframes and per-bone `variant`/`mirror` pose fields all
carry over. `mouths/` subfolders are named mouth sets the mouth node's
`variant` key selects (flat PNGs = `default` set).
`game_test_model_sample/` is a runnable demo: drop rig JSONs into its
`output/` and run `test_game.py` from that folder.

## Layout

```
riglet/         the package (editor, runtime, export)
main.py         thin CLI shim (same as `python -m riglet`)
game_test_model_sample/  cutout_player demo + sample model/output
game_test_model_sample/model/README.md  art/rig conventions
pyproject.toml  packaging (name: riglet)
requirements.txt  pygame-ce floor
```

Projects, settings, and cycle assignments are stored next to the code
(`projects.json`, `settings.json`, `cycles.json`) — machine-local, not
part of the package.
