"""Built-in procedural animation presets for the timeline editor.

Each preset is a function of audio duration returning
{bone_name: [(time, partial_pose), ...]} keyframe lists. Poses are partial
dicts (e.g. {"angle": 12.0}); Rig.set_keys fills in the defaults.

PRESETS entries are (name, fn, period_seconds) so the editor can both
replace the whole animation and insert N cycles at the playhead.
"""

import math


def _sample(fn, duration, period, dt):
    """Sample fn(phase) over [0, duration] into per-bone keyframe lists."""
    keys = {}
    t = 0.0
    while t <= duration + 1e-6:
        phi = (t % period) / period if period else 0.0
        for name, pose in fn(phi).items():
            keys.setdefault(name, []).append((round(t, 4), dict(pose)))
        t += dt
    return keys


# ---- gait (walk / stroll / run share one pose function) ----

WALK_PERIOD = 1.0   # seconds per gait cycle (2 steps)
WALK_DT = 0.2
LEG_SWING = 13.0
KNEE = 30.0
ARM_SWING = 10.0
ELBOW = 10.0
PUMP = 10.0
BOB = 5.0
SWAY = 7.0

STROLL_SPEED = 0.6    # fraction of walk speed
RUN_SPEED = 1.75      # fraction of walk speed


def _gait_pose(phi, leg, knee, arm, elbow, pump, bob, sway):
    """Gait cycle; character travels toward screen-right."""
    s = math.sin
    t = 2 * math.pi * phi
    return {
        "legL": {"angle": -leg * s(t)},
        "legR": {"angle": -leg * s(t + math.pi)},
        "shinL": {"angle": knee * max(0.0, s(t - math.pi))},
        "shinR": {"angle": knee * max(0.0, s(t))},
        "armL": {"angle": -arm * s(-t )},
        "armR": {"angle": -arm * s(-t+ math.pi)},
        "foreL": {"angle": -(elbow + pump * s(-t ))},
        "foreR": {"angle": -(elbow + pump * s(-t+ math.pi))},
        "hips": {"dx": -sway * s(t), "dy": bob * math.cos(2 * t),
                 "angle": 4.0 * s(t)},
        "torso": {"angle": -3.0 * s(t), "dy": -2.0},
        "head": {"angle": 2.0 * s(t), "dy": 1.0},
    }


def _gait(duration, period, **overrides):
    params = dict(leg=LEG_SWING, knee=KNEE, arm=ARM_SWING, elbow=ELBOW,
                  pump=PUMP, bob=BOB, sway=SWAY)
    params.update(overrides)
    dt = min(WALK_DT, period / 4.0)
    return _sample(lambda phi: _gait_pose(phi, **params),
                   duration, period, dt)


def stroll(duration):
    """0.6x walk speed, reduced amplitudes."""
    return _gait(duration, WALK_PERIOD / STROLL_SPEED,
                 leg=LEG_SWING * 0.75, knee=KNEE * 0.8,
                 arm=ARM_SWING * 0.75, elbow=ELBOW * 0.8,
                 pump=PUMP * 0.8, bob=BOB * 0.8, sway=SWAY * 0.7)


def walk(duration):
    return _gait(duration, WALK_PERIOD)


def run(duration):
    """1.75x walk speed, exaggerated amplitudes."""
    return _gait(duration, WALK_PERIOD / RUN_SPEED,
                 leg=LEG_SWING * 1.4, knee=KNEE * 1.3,
                 arm=ARM_SWING * 1.6, elbow=ELBOW * 1.5,
                 pump=PUMP * 1.4, bob=BOB * 1.6, sway=SWAY * 1.3)


# ---- idle ----

IDLE_PERIOD = 3.2
IDLE_DT = 0.25


def _idle_pose(phi):
    """Subtle idle: breathing sway, weight shift, micro arm motion."""
    s = math.sin
    t2 = 2 * math.pi * phi
    return {
        "hips": {"dx": 2.0 * s(t2), "dy": 1.5 * s(2 * t2)},
        "torso": {"angle": 1.5 * s(t2 + 0.4), "dy": -1.0 * s(2 * t2)},
        "head": {"angle": -1.0 * s(t2 + 0.9), "dy": 0.5 * s(2 * t2 + 1.0)},
        "armL": {"angle": -2.0 * s(t2)},
        "armR": {"angle": -2.0 * s(t2 + math.pi)},
        "foreL": {"angle": -4.0 * s(t2 + 0.5)},
        "foreR": {"angle": -4.0 * s(t2 + math.pi + 0.5)},
    }


def idle(duration):
    return _sample(_idle_pose, duration, IDLE_PERIOD, IDLE_DT)


PRESETS = [
    ("idle", idle, IDLE_PERIOD),
    ("stroll", stroll, WALK_PERIOD / STROLL_SPEED),
    ("walk", walk, WALK_PERIOD),
    ("run", run, WALK_PERIOD / RUN_SPEED),
]

__all__ = ["PRESETS"]
