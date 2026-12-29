# Model

Character art + rig config for the avatar pipeline. `config.json` holds the
node tree (`nodes`), draw order (`render_order`), face/mouth settings — edit
it through the rig editor (`python rig_editor.py`, `--rig`, or `R` in the
timeline editor), not by hand.

## Standard rig

The rig editor's **standard rig** button assembles a symmetric humanoid from
the PNGs in this folder. It looks for these slots:

| slot         | used by            |
|--------------|--------------------|
| `hip`        | hips               |
| `torso`      | torso              |
| `head`       | head               |
| `upper_leg`  | legL / legR        |
| `lower_leg`  | shinL / shinR      |
| `foot`       | footL / footR      |
| `upper_arm`  | armL / armR        |
| `lower_arm`  | foreL / foreR      |
| `hand`       | handL / handR      |
| `eye_open`/`eye` | eyeL / eyeR (blink) |
| `eyebrow`    | browL / browR      |

Mouth shapes are the PNGs in `mouths/` (`A.png`…`X.png`); the mouth
node just needs `role: "mouth"` and any image name from that folder.
Subfolders of `mouths/` are named **mouth sets** (e.g. `mouths/front/`,
`mouths/side/`) holding the same shape names — the mouth node's `variant`
keyframe selects the set (0 = first/`default`, then alphabetical), so
different camera angles can have their own viseme art. Flat `mouths/*.png`
is a single `default` set.

## Filename convention

Side-specific art uses `_left` / `_right` suffixes:

- `upper_arm_left.png` + `upper_arm_right.png` — dedicated per-side art
- `upper_arm.png` — shared art used for both sides

Resolution order:

- **left** parts: `<slot>_left.png` → `<slot>.png`
- **right** parts: `<slot>_right.png` → `<slot>_left.png` → `<slot>.png`

A missing `_right` variant falls back to the left/shared image and the node's
`mirror` flag flips it. Side-specific files (`*_left.png`, `*_right.png`)
are assumed correctly oriented, so `mirror` is forced off for them — shared
files keep whatever `mirror` the template/node specifies.

Center parts (hip, torso, head) only look for `<slot>.png`.

### Eyes and closed variants

Eye slots accept either naming scheme — sided files win over shared ones:

- `eye_open_left.png` / `eye_open_right.png` (or shared `eye_open.png`)
- `eye_left.png` / `eye_right.png` (or shared `eye.png`)

Brows: `eyebrow_left.png` / `eyebrow_right.png` (or shared `eyebrow.png`).

On blinks, an `eye`-role node swaps to a closed variant when one exists,
resolved next to the open image as `eye_closed.png`, `eye_closed_left.png`,
`eye_left_closed.png`, etc. Without one it falls back to squashing the open
sprite vertically.

## Tips

- Parts are positioned by dragging joints; `P` toggles pivot-drag mode to
  re-anchor a sprite on its joint.
- `eye` role nodes blink automatically (closed variant or squash); `mouth`
  role nodes are drawn with the active lipsync shape automatically.
- Steppers: plain click = coarse step, **Shift**+click = fine step.
