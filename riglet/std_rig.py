"""Standard humanoid rig template for the rig editor.

Node names match the classic skeleton (hips, torso, head, armL/foreL/handL,
legL/shinL/footL, ...) so animation presets keep working. Joint positions,
rest angles and part tuning mirror the tuned rig in model/config.json —
asymmetric on purpose. List order is the default draw order (parents may
appear after children; the skeleton topo-sorts).

Image slots resolve filenames with a side convention:

- center parts: ``<slot>.png``
- left parts:   ``<slot>_left.png`` falling back to ``<slot>.png``
- right parts:  ``<slot>_right.png``, then ``<slot>_left.png`` (mirrored),
                then ``<slot>.png`` (mirrored)

A slot may be a tuple of names; sided variants of *all* slots are tried
before shared ones, so ``eye_left.png`` beats ``eye_open.png``. Eyes use
slots ``("eye_open", "eye")`` so both ``eye_open_left.png`` and
``eye_left.png`` work; brows use ``eyebrow``. Eye parts also pick up a
closed variant automatically at render time (``eye_closed_left.png``,
``eye_left_closed.png``, ...).

Side-specific files (``*_left.png`` / ``*_right.png``) are assumed correctly
oriented, so ``mirror`` is forced off for them; shared ``<slot>.png`` files
keep the mirror flag from the template (which was tuned for the shared art).
"""

# (name, parent, x, y, a0, role, slot, side, part)
# part keys: pivot, scale, angle, mirror, limb, image (explicit)
_NODES = [
    ("armR", "torso",   60.49,  -88.01, -6.4, "", "upper_arm", "R",
     dict(pivot=[71.1, 72.2], scale=0.3, mirror=False)),
    ("foreR", "armR",    4.8,   95.06,  0.0, "", "lower_arm", "R",
     dict(pivot=[31.6, 21.5], scale=0.3, mirror=False)),
    ("handR", "foreR",   3.22,   59.54,  0.0, "", "hand", "R",
     dict(pivot=[37.5, 1.0], scale=0.3, mirror=False)),
    ("footR", "shinR",   0.04,  129.8,   0.0, "", "foot", "R",
     dict(pivot=[58.3, 33.6], scale=0.3, mirror=False)),
    ("shinR", "legR",   19.34,  155.42,  0.0, "", "lower_leg", "R",
     dict(pivot=[73.9, 53.8], scale=0.3, mirror=False)),
    ("legR", "hips",    23.51,   -4.69,  2.3, "", "upper_leg", "R",
     dict(pivot=[86.4, 33.3], scale=0.3, mirror=False)),
    ("footL", "shinL",   0.31,  126.61,  0.0, "", "foot", "L",
     dict(pivot=[61.2, 36.2], scale=0.3, mirror=False)),
    ("shinL", "legL",   26.3,   155.83,  0.0, "", "lower_leg", "L",
     dict(pivot=[82.9, 68.5], scale=0.3, mirror=False)),
    ("legL", "hips",   -34.42,    3.76,  2.8, "", "upper_leg", "L",
     dict(pivot=[71.4, 40.8], scale=0.3, mirror=False)),
    ("hips",  None,    408.32,  405.0,   2.6, "", "hip", None,
     dict(pivot=[195.8, 221.3], scale=0.3, mirror=False)),
    ("torso", "hips",   -2.35,  -69.89,  1.5, "", "torso", None,
     dict(pivot=[244.8, 471.7], scale=0.3, mirror=False)),
    ("armL", "torso",  -55.05,  -94.06,  0.0, "", "upper_arm", "L",
     dict(pivot=[47.5, 42.2], scale=0.3, mirror=True)),
    ("foreL", "armL",  -14.0,   100.0,   0.0, "", "lower_arm", "L",
     dict(pivot=[38.5, 18.3], scale=0.3, mirror=False)),
    ("handL", "foreL",  3.36,   62.21,   0.0, "", "hand", "L",
     dict(pivot=[37.4, 8.5], scale=0.3, mirror=True)),
    ("head", "torso",    1.8,  -139.05,  0.0, "", "head", None,
     dict(pivot=[137.9, 295.7], scale=0.3, mirror=False)),
    ("mouth", "head",    0.0,     0.0,   0.0, "mouth", None, None,
     dict(image="X.png",
          pivot=[42.5, 31.0], scale=0.3)),
    ("eyeL",  "head",   -11.5,   -34.1,  0.0, "eye", ("eye_open", "eye"),
     "L", dict(pivot=[25.5, 7.5], scale=0.3, mirror=False)),
    ("eyeR",  "head",    11.5,   -34.1,  0.0, "eye", ("eye_open", "eye"),
     "R", dict(pivot=[25.5, 7.5], scale=0.3, mirror=False)),
    ("browL", "head",   -11.7,   -42.5,  0.0, "", "eyebrow", "L",
     dict(pivot=[33.5, 10.0], scale=0.3, mirror=False)),
    ("browR", "head",    11.7,   -42.5,  0.0, "", "eyebrow", "R",
     dict(pivot=[33.5, 10.0], scale=0.3, mirror=True)),
]


def _resolve(slot, side, files):
    """Pick the image filename for a slot; returns (name, side_specific).

    slot may be a string or tuple of slot names. Sided variants of every
    slot are tried before shared ``<slot>.png`` files.
    """
    slots = (slot,) if isinstance(slot, str) else tuple(slot)
    if side == "L":
        groups = [[f"{s}_left.png" for s in slots],
                  [f"{s}.png" for s in slots]]
    elif side == "R":
        groups = [[f"{s}_right.png" for s in slots],
                  [f"{s}_left.png" for s in slots],
                  [f"{s}.png" for s in slots]]
    else:
        groups = [[f"{s}.png" for s in slots]]
    for group in groups:
        for c in group:
            if c in files:
                return c, c.endswith(("_left.png", "_right.png"))
    return None, False


def build_standard_rig(files):
    """Build the standard rig node list.

    files: set of PNG filenames available in the model directory.
    Nodes whose image can't be resolved are still created as bare joints.
    """
    nodes = []
    for name, parent, x, y, a0, role, slot, side, part in _NODES:
        node = {"name": name, "parent": parent, "x": x, "y": y, "a0": a0}
        if role:
            node["role"] = role
        p = dict(part)
        # explicit defaults so PART_DEFAULTS can't leak limb/angle/mirror
        # values from same-named legacy entries into the merged cfg
        p.setdefault("angle", 0.0)
        p.setdefault("limb", False)
        p.setdefault("mirror", False)
        has_part = False
        if slot:
            img, dedicated = _resolve(slot, side, files)
            if img is not None:
                p["image"] = img
                if dedicated:
                    p["mirror"] = False
                has_part = True
        else:
            has_part = "image" in p
        if has_part:
            node["part"] = p
        nodes.append(node)
    return nodes
