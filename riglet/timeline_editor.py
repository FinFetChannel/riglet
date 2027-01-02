"""Interactive timeline editor for bone animation and export."""

import copy
import importlib
import json
import math
import os
import threading

from .audio import audio_duration, resolve_audio
from .editor_view import View
from .export import (ExportAborted, export_animation, export_dir_path,
                     export_file_path, export_png_sequence,
                     export_preview, export_rig_json, export_video)
from . import cycles as cycles_mod
from . import presets as presets_mod
from .lipsync import REST_SHAPE, get_cues, make_shape_lookup
from . import paths
from .paths import CANVAS_H, CANVAS_W, FPS
from .pg_render import (load_mouth_sets_pg as load_mouth_sets,
                        load_parts_pg, render_frame)
from .rig import (
    BONE_BY_NAME, BONE_COLORS, BONES, KEY_SNAP, PAINT_ORDER, SELECTABLE,
    Rig, apply_model_config,
    bone_handle, bone_origin, coincident_jitter, lin_apply, mat_lin_inv,
    pick_bone, reset_model_bones, world_parent_matrix,
)
from .timeline import load_rig, save_rig


def _load_presets():
    """Hot-reload presets.py so edits apply without restarting the editor."""
    importlib.reload(presets_mod)
    return presets_mod.PRESETS


def _rig_fingerprint(rig):
    return json.dumps(rig.keys, sort_keys=True)


# (name, description, kind, file tag) shown in the render menu
EXPORT_ITEMS = [
    ("preview", "400x400 - 12fps", "preview", "prev"),
    ("webm", "800x800 - 24fps - VP9", "video", "webm"),
    ("webm HQ", "1600x1600 - 24fps - VP9", "video_hq", "hq"),
    ("png seq", "800x800 - 24fps", "png", "png"),
    ("png HQ", "1600x1600 - 24fps", "png_hq", "pnghq"),
    ("rig json", "timeline data for games", "json", "rig"),
    ("cycles", "cycle loops for games", "cycles", "cycle"),
]


def _load_cycles():
    """Resolve all cycle slots to (name, period, keys) or None.

    Slots 0-8 back the number keys 1-9; higher slots are overlay-only.
    """
    importlib.reload(presets_mod)
    slots = cycles_mod.load_slots()
    out = []
    for i in range(cycles_mod.N_SLOTS):
        entry = slots.get(i)
        out.append(cycles_mod.entry_cycle(entry, presets_mod.PRESETS)
                   if entry else None)
    return out


def _ik_children(name):
    return [b["name"] for b in BONES if b["parent"] == name]


# Core bones only join the IK chain when there is no limb joint to use, so
# dragging a hand bends the arm instead of swinging the whole torso.
IK_CORE = ("hips", "torso")


def _ik_chain(name):
    """Joints that may rotate to reach toward a target, closest first.

    A bone with exactly one child joins the chain itself and aims its child's
    joint at the cursor, so mid-limb grabs can bend that joint. Core bones
    are dropped while limb ancestors remain, and the root is only kept when
    it is the sole ancestor.
    """
    ancestors = []
    parent = BONE_BY_NAME[name]["parent"]
    while parent is not None:
        ancestors.append(parent)
        parent = BONE_BY_NAME[parent]["parent"]
    if len(ancestors) > 1:
        ancestors.pop()
    noncore = [a for a in ancestors if a not in IK_CORE]
    if noncore:
        ancestors = noncore
    if len(_ik_children(name)) == 1:
        ancestors.insert(0, name)
    return ancestors


def _ik_effector(world, name):
    """World point placed under the cursor: the child joint for limb
    segments, otherwise the bone's own origin."""
    kids = _ik_children(name)
    return bone_origin(world, kids[0] if len(kids) == 1 else name)


def _ik_solve(rig, t, bone_name, target, passes=16):
    """CCD IK: rotate chain joints so the effector nears target.

    Each joint aims the effector at the target, closest joint first.
    Only writes angle keys, so the chain stays connected (no dx/dy offsets).
    """
    chain = _ik_chain(bone_name)
    if not chain:
        return
    kids = _ik_children(bone_name)
    end_name = kids[0] if len(kids) == 1 else bone_name
    for _ in range(passes):
        for anc in chain:
            world = rig.compute_world(t)
            ox, oy = bone_origin(world, anc)
            ex, ey = bone_origin(world, end_name)
            vx, vy = ex - ox, ey - oy
            wx, wy = target[0] - ox, target[1] - oy
            if math.hypot(vx, vy) < 1e-6 or math.hypot(wx, wy) < 1e-6:
                continue
            cur = math.degrees(math.atan2(vy, vx))
            want = math.degrees(math.atan2(wy, wx))
            delta = (want - cur + 180.0) % 360.0 - 180.0
            if abs(delta) < 0.05:
                continue
            _, kp = rig.ensure_key(anc, t)
            kp["angle"] = (kp["angle"] + delta + 180.0) % 360.0 - 180.0


def run_editor(cycle=None, screen=None):
    """Run the timeline editor.

    cycle=None edits rig.json against the audio as usual. cycle={"name",
    "period", "keys"} edits a single loop with no audio; on save it returns
    the baked keyframes instead of writing rig.json. screen may be passed by
    a parent editor to reuse the display surface.
    """
    import pygame

    cycle_mode = cycle is not None
    result = {"keys": None}

    if not pygame.get_init():
        pygame.init()
    if not pygame.mixer.get_init():
        pygame.mixer.init()

    def _silent_duration():
        end = 0.0
        for kf in rig.keys.values():
            for kt, _ in kf:
                end = max(end, kt)
        return max(4.0, end + 1.0)

    def apply_silent():
        nonlocal shape_at, duration, cues
        shape_at = lambda t: REST_SHAPE
        duration = _silent_duration()
        cues = None

    def finish_audio_load(job):
        """Apply a finished cue job; runs on the main thread."""
        nonlocal audio, shape_at, duration, cues
        try:
            if job["error"] is not None:
                raise job["error"]
            cues = job["cues"]
            shape_at = make_shape_lookup(job["cues"])
            duration = audio_duration(job["path"]) or 0.0
            pygame.mixer.music.load(job["path"])
        except Exception as exc:
            print(f"cannot use audio '{job['path']}': {exc}"
                  " - running silent")
            audio = None
            apply_silent()

    def start_audio_load():
        """Generate mouth cues in a worker thread; UI stays responsive."""
        nonlocal audio_job
        if audio is None:
            audio_job = None
            apply_silent()
            return
        path = audio
        job = {"path": path, "done": False, "cues": None, "error": None}

        def work():
            try:
                job["cues"] = get_cues(path)
            except Exception as exc:
                job["error"] = exc
            job["done"] = True

        threading.Thread(target=work, daemon=True).start()
        audio_job = job

    audio_job = None
    audio_cands = []
    cues = None
    if cycle_mode:
        rig = Rig()
        rig.period = float(cycle["period"])
        for bname, kf in cycle["keys"].items():
            if bname in rig.keys:
                rig.set_keys(bname, kf)
        mouths = load_mouth_sets()
        parts = load_parts_pg()
        shape_at = lambda t: REST_SHAPE
        duration = float(cycle["period"])
        result["period"] = duration
        audio = None
    else:
        rig, audio, saved_duration = load_rig(paths.TIMELINE_FILE)
        mouths = load_mouth_sets()
        parts = load_parts_pg()
        audio, audio_cands = resolve_audio(audio)
        shape_at = lambda t: REST_SHAPE
        duration = (saved_duration if saved_duration
                    else _silent_duration())
        if audio is not None:
            start_audio_load()
    saved_fp = _rig_fingerprint(rig)

    TL_H = 48
    if screen is None:
        screen = pygame.display.set_mode((CANVAS_W + 200, CANVAS_H + TL_H))
        pygame.display.set_caption(
            f"riglet - {paths.project_title()}"
            + (f" · {cycle['name']}" if cycle_mode else ""))
    clock = pygame.time.Clock()
    font = pygame.font.SysFont("monospace", 16)
    small = pygame.font.SysFont("monospace", 14)

    state = {"playing": False, "base": 0.0, "play_t0": 0.0}
    shift_held = False
    sel = (SELECTABLE.index("armL") if "armL" in SELECTABLE else 0)
    held = set()
    adj_active = False
    handle_state = {"rot": True, "scale": True, "ik": True, "move": False}
    prompt = None
    if audio_cands:
        prompt = ("audio_pick", audio_cands)
    drag = {"bone": None, "mode": "move", "last": None, "center": None,
            "axis": None, "undo_pushed": False, "ik_from": None,
            "ik_start": None}
    view = View()
    w2s = view.w2s
    s2w = view.s2w

    def music_ready():
        return audio is not None and audio_job is None

    def playhead():
        if cycle_mode:
            return state["base"] % duration
        if state["playing"]:
            if music_ready():
                pos = pygame.mixer.music.get_pos() / 1000.0
                return state["base"] + max(pos, 0.0)
            return state["base"] + (pygame.time.get_ticks()
                                    - state["play_t0"]) / 1000.0
        return state["base"]

    def start_playing():
        if not cycle_mode:
            if music_ready():
                pygame.mixer.music.play(start=state["base"])
            else:
                state["play_t0"] = pygame.time.get_ticks()
        state["playing"] = True

    def pause():
        state["base"] = min(playhead(), duration)
        if not cycle_mode and music_ready():
            pygame.mixer.music.pause()
        state["playing"] = False

    def seek(t):
        # quantize to frame boundaries so stepping/scrubbing is frame-accurate
        t = round(max(0.0, min(t, duration)) * FPS) / FPS
        state["base"] = min(t, duration)
        if cycle_mode or not music_ready():
            return
        pygame.mixer.music.play(start=state["base"])
        if not state["playing"]:
            pygame.mixer.music.pause()

    def jump_key(direction):
        if not SELECTABLE:
            return
        name = SELECTABLE[sel]
        times = rig.times.get(name, [])
        cur = playhead()
        if direction < 0:
            cand = [kt for kt in times if kt < cur - 1e-4]
            target = max(cand) if cand else None
        else:
            cand = [kt for kt in times if kt > cur + 1e-4]
            target = min(cand) if cand else None
        if target is not None:
            seek(target)

    def save():
        nonlocal running, saved_fp
        if cycle_mode:
            result["keys"] = {
                b: [(round(t, 4), p) for t, p in rig.keys[b]
                    if t < duration - 1e-4]
                for b in rig.keys if rig.keys[b]
            }
            result["period"] = duration
        else:
            save_rig(paths.TIMELINE_FILE, rig, audio, cues, duration)
        saved_fp = _rig_fingerprint(rig)

    def load_cycle(idx):
        cyc = _load_cycles()[idx]
        if not cyc:
            return
        tiled = cycles_mod.tile_cycle(cyc, 0.0, duration)
        push_undo()
        for bname in rig.keys:
            rig.set_keys(bname, tiled.get(bname, []))

    def insert_cycle(idx, t0, cycles, blend=True):
        """Overwrite [t0, t0 + cycles*period) with slot keys, keep the rest.

        blend=True only touches bones the cycle animates; blend=False wipes
        every bone's keys in the span first (full replace)."""
        cyc = _load_cycles()[idx]
        if not cyc:
            return
        span = min(cycles * cyc[1], duration - t0)
        if span <= 0:
            return
        tiled = cycles_mod.tile_cycle(cyc, t0, span)
        # carry the current root transform into the inserted keys: shift the
        # cycle by (current pose - its own start pose) so the first inserted
        # frame matches where the puppet is now, motion preserved
        hips_keys = tiled.get("hips", [])
        if hips_keys and "hips" in rig.keys:
            cur = rig.pose("hips", t0)
            p0 = dict(min(hips_keys, key=lambda kp: kp[0])[1])
            for _kt, p in hips_keys:
                p["dx"] += cur["dx"] - p0["dx"]
                p["dy"] += cur["dy"] - p0["dy"]
                p["angle"] += cur["angle"] - p0["angle"]
                p["scale"] *= (cur["scale"] / p0["scale"]
                               if p0["scale"] else 1.0)
        lo, hi = t0, t0 + span
        push_undo()
        for bname in rig.keys:
            if blend and bname not in tiled:
                continue    # bones the cycle doesn't animate keep their keys
            kept = [(t, p) for t, p in rig.keys[bname]
                    if t < lo - 1e-4 or t > hi + 1e-4]
            rig.set_keys(bname, kept + tiled.get(bname, []))

    def load_preset_into_cycle(idx):
        """Cycle mode: bake one period of a generated preset into the loop."""
        plist = _load_presets()
        if idx >= len(plist):
            return
        _, fn, _ = plist[idx]
        keys = cycles_mod.normalize_keys(fn(duration), duration)
        # carry the current hips transform into the baked preset, same as
        # insert_cycle: shift by (current pose - preset start pose)
        hips_keys = keys.get("hips", [])
        if hips_keys and "hips" in rig.keys:
            cur = rig.pose("hips", playhead())
            p0 = dict(hips_keys[0][1])
            for _kt, p in hips_keys:
                p["dx"] += cur["dx"] - p0["dx"]
                p["dy"] += cur["dy"] - p0["dy"]
                p["angle"] += cur["angle"] - p0["angle"]
                p["scale"] *= (cur["scale"] / p0["scale"]
                               if p0["scale"] else 1.0)
        push_undo()
        for bname in rig.keys:
            rig.set_keys(bname, keys.get(bname, []))

    def enter_rig():
        nonlocal rig, mouths, parts, sel, saved_fp
        if not cycle_mode:
            save()
        pause()
        from .rig_editor import run_rig_editor
        run_rig_editor(screen)
        reset_model_bones()
        apply_model_config()
        mouths = load_mouth_sets()
        parts = load_parts_pg()
        old_keys, period = rig.keys, rig.period
        rig = Rig()
        rig.period = period
        for bname in rig.keys:
            if bname in old_keys:
                rig.set_keys(bname, old_keys[bname])
        sel = min(sel, max(0, len(SELECTABLE) - 1))
        saved_fp = _rig_fingerprint(rig)

    undo_stack = []
    redo_stack = []

    def snap_keys():
        return copy.deepcopy(rig.keys)

    def push_undo():
        undo_stack.append(snap_keys())
        if len(undo_stack) > 50:
            undo_stack.pop(0)
        redo_stack.clear()

    def restore_keys(keys):
        for name in rig.keys:
            rig.keys[name] = copy.deepcopy(keys.get(name, []))
            rig.times[name] = [t for t, _ in rig.keys[name]]

    def do_undo():
        if undo_stack:
            redo_stack.append(snap_keys())
            restore_keys(undo_stack.pop())

    def do_redo():
        if redo_stack:
            undo_stack.append(snap_keys())
            restore_keys(redo_stack.pop())

    def clear_all():
        push_undo()
        for name in rig.keys:
            rig.keys[name] = []
            rig.times[name] = []

    tl_buttons = []
    render_buttons = []
    render_menu = False
    render_sel = 0
    cycle_ui = None        # insert-cycle overlay state
    cycle_buttons = []

    def _is_mouth_node(name):
        return BONE_BY_NAME.get(name, {}).get("role") == "mouth"

    def _variant_list(name):
        if _is_mouth_node(name):
            # mouth sets double as variants; index 0 is the first set,
            # so only sets[1:] appear here (same convention as parts)
            return [(sname, None) for sname, _ in mouths[1:]]
        return (parts.get(name) or {}).get("variants") or []

    def _variant_label(name, vi):
        if _is_mouth_node(name):
            if 0 <= vi < len(mouths):
                return mouths[vi][0]
            return f"#{vi}"
        v = _variant_list(name)
        if vi <= 0:
            return "default"
        if vi <= len(v):
            return v[vi - 1][0]
        return f"#{vi}"

    def tl_action(act):
        nonlocal sel, prompt, running, duration, render_menu, render_sel
        nonlocal cycle_ui
        cur = playhead()
        if act == "play":
            if state["playing"]:
                pause()
            else:
                start_playing()
        elif act == "seek_back":
            seek(max(0.0, cur - 0.1))
        elif act == "seek_fwd":
            seek(min(duration, cur + 0.1))
        elif act == "bone_prev":
            if SELECTABLE:
                sel = (sel - 1) % len(SELECTABLE)
        elif act == "bone_next":
            if SELECTABLE:
                sel = (sel + 1) % len(SELECTABLE)
        elif act == "key_prev":
            jump_key(-1)
        elif act == "key_next":
            jump_key(1)
        elif act == "handle_mode":
            # joint drag: IK <-> move; rot+scale handles always on
            handle_state["move"] = not handle_state["move"]
            handle_state["ik"] = not handle_state["ik"]
        elif act == "mirror":
            if not SELECTABLE:
                return
            push_undo()
            name = SELECTABLE[sel]
            _, kp = rig.ensure_key(name, cur)
            kp["mirror"] = 0.0 if kp.get("mirror", 0.0) > 0.5 else 1.0
        elif act in ("swap", "swap_prev", "swap_next"):
            if not SELECTABLE:
                return
            name = SELECTABLE[sel]
            n = 1 + len(_variant_list(name))
            if n < 2:
                print(f"{name}: no part variants")
                return
            push_undo()
            _, kp = rig.ensure_key(name, cur)
            vi = int(kp.get("variant", 0.0) + 0.5)
            step = -1 if act == "swap_prev" else 1
            kp["variant"] = float((vi + step) % n)
        elif act == "del":
            if not SELECTABLE:
                return
            push_undo()
            rig.delete_near(SELECTABLE[sel], cur)
        elif act == "snap":
            # backfill a key one frame before the playhead, copying the
            # previous keyframe's pose, so the upcoming transition is
            # (nearly) instant
            if not SELECTABLE:
                return
            name = SELECTABLE[sel]
            kf = rig.keys[name]
            snap_t = cur - 1.0 / FPS
            period = rig.period or 0.0
            slot = round(snap_t * FPS) / FPS
            if period:
                slot %= period
            # previous key = latest keyframe before the snap slot itself,
            # so an existing key on the slot is replaced, not copied
            prev = max(((kt, p) for kt, p in kf if kt < slot - 1e-3),
                       key=lambda kp: kp[0], default=None)
            if prev is None:
                print(f"{name}: no previous keyframe to copy")
                return
            push_undo()
            rig.delete_near(name, slot, window=KEY_SNAP * 0.6)
            _, kp = rig.ensure_key(name, slot)
            kp.update(prev[1])
            print(f"{name}: held pose until {cur:.2f}s")
        elif act in ("hips_minus", "hips_plus"):
            if "hips" not in rig.keys:
                return
            push_undo()
            _, kp = rig.ensure_key("hips", cur)
            f = 1 / 1.12 if act == "hips_minus" else 1.12
            kp["scale"] = min(max(float(kp.get("scale", 1.0)) * f,
                                  0.3), 2.5)
        elif act in ("dur_minus", "dur_plus"):
            step = 0.1 if shift_held else 1.0
            duration = max(1.0, round(
                duration + (step if act == "dur_plus" else -step), 2))
            state["base"] = min(state["base"], duration)
            if cycle_mode:
                # the loop period IS the duration; keep key times wrapped
                # into [0, period) and drop keys the shorter loop excludes
                rig.period = duration
                for bname in rig.keys:
                    kept = [(t, p) for t, p in rig.keys[bname]
                            if t < duration - 1e-4]
                    if len(kept) != len(rig.keys[bname]):
                        rig.set_keys(bname, kept)
        elif act == "clear":
            clear_all()
        elif act == "undo":
            do_undo()
        elif act == "redo":
            do_redo()
        elif act == "save":
            save()
        elif act == "render_menu":
            render_menu = True
            render_sel = 0
        elif act == "export_json":
            export_json()
        elif act == "cycle_insert":
            if not cycle_mode:
                open_cycle_ui()
        elif act == "rig":
            enter_rig()
        elif act == "cycles":
            pause()
            from .cycles_editor import run_cycles_editor
            run_cycles_editor(screen)
        elif act == "back":
            if _rig_fingerprint(rig) != saved_fp:
                prompt = "save"
            else:
                running = False


    def run_render_choice(i):
        nonlocal render_menu
        render_menu = False
        save()
        name, _, kind, tag = EXPORT_ITEMS[i]
        prog = lambda f: export_progress(name.lower(), f)
        try:
            if kind == "preview":
                export_preview(audio, abort=export_abort,
                               out=export_file_path(tag), progress=prog)
            elif kind == "video":
                export_video(audio, abort=export_abort,
                             out=export_file_path(tag), progress=prog)
            elif kind == "video_hq":
                export_video(
                    audio, abort=export_abort,
                    out=export_file_path(tag),
                    width=1600, height=1600, fps=FPS, crf=22, cpu_used=2,
                    audio_bitrate="256k", progress=prog)
            elif kind == "png":
                export_png_sequence(audio, abort=export_abort,
                                    out_dir=export_dir_path(tag),
                                    progress=prog)
            elif kind == "png_hq":
                export_png_sequence(audio, abort=export_abort,
                                    out_dir=export_dir_path(tag), width=1600,
                                    progress=prog)
            elif kind == "json":
                export_rig_json()
            else:  # cycles — one rig-compatible JSON per filled slot
                n = 0
                for idx, cyc in enumerate(_load_cycles()):
                    if not cyc:
                        continue
                    cname, period, keys = cyc
                    safe = "".join(c if c.isalnum() or c in "-_"
                                   else "_" for c in (cname or "")) \
                        or f"slot{idx + 1}"
                    export_animation(
                        {"name": cname, "period": period,
                         "keyframes": keys},
                        f"cycle_{safe}")
                    n += 1
                if not n:
                    print("no cycles to export")
        except ExportAborted:
            pass
        except Exception as exc:
            print(f"render failed: {exc}")

    def export_json():
        """Export animation JSON: the timeline, or the cycle being edited."""
        if cycle_mode:
            name = cycle.get("name") or "cycle"
            safe = "".join(c if c.isalnum() or c in "-_" else "_"
                           for c in name) or "cycle"
            export_animation(
                {"name": name, "period": duration,
                 "keyframes": cycles_mod.normalize_keys(rig.keys, duration)},
                f"cycle_{safe}")
        else:
            dst = export_file_path("rig", "json")
            save_rig(dst, rig, audio, cues, duration)

    def cycle_ui_activate(act):
        """Apply a cycle-overlay action (shared by keys and clicks)."""
        nonlocal cycle_ui
        ui = cycle_ui
        ph = ui["phase"]
        if ph == "slot":
            ui["idx"], ui["name"] = act[1], act[2]
            period = next((p for s, _n, p in ui["slots"] if s == act[1]),
                          1.0)
            remain = max(0.0, duration - playhead())
            ui["max_count"] = (max(1, math.ceil(remain / period - 1e-6))
                              if period > 0 else 1)
            ui["phase"], ui["sel"], ui["count"] = "count", 0, 1
        elif ph == "count":
            if act[0] == "c_adj":
                ui["count"] = max(1, min(ui["max_count"],
                                         ui["count"] + act[1]))
            elif act[0] == "c_blend":
                ui["blend"] = not ui["blend"]
            elif act[0] == "c_insert":
                insert_cycle(ui["idx"], playhead(), ui["count"],
                             ui["blend"])
                cycle_ui = None
            elif act[0] == "c_fill":
                insert_cycle(ui["idx"], playhead(), ui["max_count"],
                             ui["blend"])
                cycle_ui = None
            elif act[0] == "c_replace":
                ui["phase"], ui["sel"] = "replace", 0
            else:
                ui["phase"], ui["sel"], ui["scroll"] = "slot", 0, 0
        else:
            if act[0] == "r_ok":
                load_cycle(ui["idx"])
                cycle_ui = None
            else:
                ui["phase"], ui["sel"] = "count", 2

    def open_cycle_ui(idx=None):
        """Open the insert-cycle overlay; idx pre-picks a slot (number keys)."""
        nonlocal cycle_ui
        cl = _load_cycles()
        slots = [(i, c) for i, c in enumerate(cl) if c]
        if not slots:
            pause()
            from .cycles_editor import run_cycles_editor
            run_cycles_editor(screen)
            return
        cycle_ui = {"phase": "slot", "sel": 0, "scroll": 0,
                    "vis": max(4, (CANVAS_H - 170) // 38),
                    "slots": [(i, c[0], float(c[1])) for i, c in slots],
                    "idx": 0, "count": 1, "max_count": 1, "blend": True}
        if idx is not None and idx < len(cl) and cl[idx]:
            cycle_ui_activate(("pick", idx, cl[idx][0]))

    tx0, tx1 = 20, CANVAS_W - 20

    def to_x(t):
        return int(tx0 + (tx1 - tx0) * (t / max(duration, 1e-6)))

    GROUPS = [
        ("playback", [
            ("play/pause [SPACE]", "play"),
            ("frame [ARROWS]", "dbl:seek_back|seek_fwd")]),
        ("select", [
            ("bone [TAB]", "dbl:bone_prev|bone_next"),
            ("key [,.]", "dbl:key_prev|key_next"),
            ("undo [Ctrl^Z]", "undo"), ("redo [Ctrl^Y]", "redo")]),
        ("handles", [
            ("handle mode", "handle_mode"),
            ("mirror [M]", "mirror"), ("swap [V]", "dbl:swap_prev|swap_next")]),
        ("edit", [
            ("remove key [BKSP]", "del"), ("snap hold [H]", "snap"),
            ("clear all [DEL]", "clear"),
            ("insert cycle [I]", "cycle_insert")]),
        ("save", [("save [S]", "save")]),
        ("render", [("render [ENTER]", "render_menu")]),
        ("json", [("export json [J]", "export_json")]),
        ("editors", [("rig [R]", "rig"),
                     ("cycles [N]", "cycles")]),
        ("duration", [("duration", "dbl:dur_minus|dur_plus")]),
    ]
    if cycle_mode:
        GROUPS = [g for g in GROUPS if g[0] != "render"]
        GROUPS = [("period", [("period", "dbl:dur_minus|dur_plus")])
                  if h == "duration" else (h, defs)
                  for h, defs in GROUPS]
        GROUPS = [(h, [d for d in defs
                       if d[1] not in ("cycles", "cycle_insert")])
                  for h, defs in GROUPS]
        GROUPS.append(("cycle", [("back to cycles [ESC]", "back")]))

    def btn_color(act):
        if act == "play":
            return (70, 90, 60)
        if act == "render_menu":
            return (205, 45, 45)
        if act in ("rig", "cycles", "back"):
            return ((60, 130, 190) if act == "rig"
                    else (80, 85, 170) if act == "cycles"
                    else (45, 100, 215))
        if act == "save":
            return (55, 105, 105)
        if act in ("del", "clear"):
            return (115, 70, 70)
        if act == "handle_mode" or act == "mirror" \
                or act == "swap" or act.startswith("dbl:swap"):
            return (85, 70, 115)
        return (55, 65, 80)

    # key repeat rates (per second)
    ADJ = {
        pygame.K_a: ("angle", -140.0), pygame.K_d: ("angle", 140.0),
        pygame.K_q: ("scale", -1.2),  pygame.K_e: ("scale", 1.2),
        pygame.K_w: ("dy", -260.0),   pygame.K_s: ("dy", 260.0),
        pygame.K_z: ("dx", -260.0),   pygame.K_x: ("dx", 260.0),
    }

    def draw_tl_panel():
        del tl_buttons[:]
        pygame.draw.rect(screen, (35, 38, 44),
                         (CANVAS_W, 0, 200, CANVAS_H + TL_H))
        screen.blit(small.render(
            ("cycle " + cycle["name"]) if cycle_mode else
            "timeline", True, (180, 180, 180)),
            (CANVAS_W + 12, 12))
        y = 40
        for header, defs in GROUPS:
            if header == "duration" and audio is not None:
                continue    # export length comes from the audio track
            screen.blit(small.render(header, True, (130, 130, 130)),
                        (CANVAS_W + 12, y))
            y += 15
            for label, act in defs:
                if act == "play":
                    label = ("pause [SPACE]" if state["playing"]
                             else "play [SPACE]")
                elif act == "export_json" and cycle_mode:
                    label = "export cycle [J]"
                elif act == "handle_mode":
                    joint = "move" if handle_state["move"] else "ik"
                    label = f"{joint}+rot+scale [G]"
                elif act.startswith("dbl:"):
                    a1, a2 = act[4:].split("|")
                    g1 = {"seek_back": "-", "bone_prev": "<",
                          "key_prev": "<", "dur_minus": "-",
                          "swap_prev": "<"}[a1]
                    g2 = {"seek_fwd": "+", "bone_next": ">",
                          "key_next": ">", "dur_plus": "+",
                          "swap_next": ">"}[a2]
                    label = f"{g1} {label} {g2}"
                rect = pygame.Rect(CANVAS_W + 12, y, 176, 24)
                pygame.draw.rect(screen, btn_color(act), rect,
                                 border_radius=4)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=4)
                ts = small.render(label, True, (235, 235, 235))
                screen.blit(ts, (rect.centerx - ts.get_width() // 2,
                                 rect.centery - ts.get_height() // 2))
                if act.startswith("dbl:"):
                    a1, a2 = act[4:].split("|")
                    pygame.draw.line(screen, (90, 100, 115),
                                     (rect.centerx, rect.y + 4),
                                     (rect.centerx, rect.bottom - 4), 1)
                    tl_buttons.append((pygame.Rect(
                        rect.x, rect.y, rect.w // 2, rect.h), a1))
                    tl_buttons.append((pygame.Rect(
                        rect.centerx, rect.y, rect.w - rect.w // 2,
                        rect.h), a2))
                else:
                    tl_buttons.append((rect, act))
                y += 28
            y += 2

    ABORT_RECT = pygame.Rect(CANVAS_W - 118, CANVAS_H + 5, 110, 20)

    def export_abort():
        """Pump events during a render; True on ESC/Q or abort click."""
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                return True
            if (e.type == pygame.KEYDOWN
                    and e.key in (pygame.K_ESCAPE, pygame.K_q)):
                return True
            if (e.type == pygame.MOUSEBUTTONDOWN and e.button == 1
                    and ABORT_RECT.collidepoint(e.pos)):
                return True
        return False

    def export_progress(label, frac):
        pygame.draw.rect(screen, (30, 30, 30),
                         (0, CANVAS_H, CANVAS_W, TL_H))
        pygame.draw.rect(screen, (110, 45, 45), ABORT_RECT,
                         border_radius=4)
        pygame.draw.rect(screen, (220, 120, 120), ABORT_RECT, 1,
                         border_radius=4)
        at = small.render("abort [ESC]", True, (240, 200, 200))
        screen.blit(at, (ABORT_RECT.centerx - at.get_width() // 2,
                         ABORT_RECT.centery - at.get_height() // 2))
        if frac < 0:
            txt = f"{label}: analyzing audio…"
            screen.blit(small.render(txt, True, (220, 220, 220)),
                        (8, CANVAS_H + 4))
            pygame.display.flip()
            return
        txt = f"{label} {frac * 100:.0f}%"
        screen.blit(small.render(txt, True, (220, 220, 220)),
                    (8, CANVAS_H + 4))
        pygame.draw.rect(screen, (60, 60, 60),
                         (8, CANVAS_H + 26, CANVAS_W - 16, 12),
                         border_radius=3)
        pygame.draw.rect(screen, (80, 160, 80),
                         (8, CANVAS_H + 26,
                          int((CANVAS_W - 16) * frac), 12),
                         border_radius=3)
        pygame.display.flip()

    running = True
    while running:
        dt_ms = clock.tick(FPS)
        dt = dt_ms / 1000.0
        if cycle_mode and state["playing"]:
            state["base"] += dt
        if audio_job is not None and audio_job["done"]:
            job = audio_job
            audio_job = None
            if job["path"] == audio:
                finish_audio_load(job)
        t = playhead()
        if state["playing"] and not cycle_mode and t >= duration - 0.02:
            state["playing"] = False
            state["base"] = 0.0
            t = 0.0

        for e in pygame.event.get():
            if prompt is not None:
                kind = prompt[0] if isinstance(prompt, tuple) else prompt
                if e.type == pygame.QUIT:
                    running = False
                    prompt = None
                elif e.type == pygame.KEYDOWN:
                    if (isinstance(prompt, tuple)
                            and prompt[0] == "audio_pick"):
                        if pygame.K_1 <= e.key <= pygame.K_9:
                            idx = e.key - pygame.K_1
                            if idx < len(prompt[1]):
                                was = state["playing"]
                                state["base"] = min(playhead(), duration)
                                state["playing"] = False
                                audio = prompt[1][idx]
                                start_audio_load()
                                state["base"] = min(state["base"],
                                                    duration)
                                if was:
                                    start_playing()
                        prompt = None
                    elif e.key == pygame.K_y:
                        if kind == "save":
                            save()
                            running = False
                        prompt = None
                    elif e.key == pygame.K_n:
                        if kind == "save":
                            if cycle_mode:
                                result["keys"] = None
                            running = False
                        prompt = None
                    elif e.key == pygame.K_ESCAPE:
                        prompt = None
                continue
            if render_menu:
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    if e.key == pygame.K_ESCAPE:
                        render_menu = False
                    elif e.key == pygame.K_UP:
                        render_sel = (render_sel - 1) % len(EXPORT_ITEMS)
                    elif e.key == pygame.K_DOWN:
                        render_sel = (render_sel + 1) % len(EXPORT_ITEMS)
                    elif e.key == pygame.K_RETURN:
                        run_render_choice(render_sel)
                elif (e.type == pygame.MOUSEBUTTONDOWN and e.button == 1):
                    for rect, it in render_buttons:
                        if rect.collidepoint(e.pos):
                            if it[0] == "run":
                                run_render_choice(it[1])
                            break
                continue
            if cycle_ui:
                ui = cycle_ui
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    ph = ui["phase"]
                    if e.key == pygame.K_ESCAPE:
                        if ph == "slot":
                            cycle_ui = None
                        else:
                            ui["phase"], ui["sel"], ui["scroll"] = \
                                "slot", 0, 0
                    elif ph == "slot":
                        n = len(ui["slots"])
                        if e.key == pygame.K_UP:
                            ui["sel"] = (ui["sel"] - 1) % n
                        elif e.key == pygame.K_DOWN:
                            ui["sel"] = (ui["sel"] + 1) % n
                        elif e.key == pygame.K_RETURN and n:
                            i, nm, _p = ui["slots"][ui["sel"]]
                            cycle_ui_activate(("pick", i, nm))
                        sc = ui["scroll"]
                        if ui["sel"] < sc:
                            sc = ui["sel"]
                        elif ui["sel"] >= sc + ui["vis"]:
                            sc = ui["sel"] - ui["vis"] + 1
                        ui["scroll"] = sc
                    elif ph == "count":
                        if e.key in (pygame.K_LEFT, pygame.K_COMMA):
                            ui["count"] = max(1, ui["count"] - 1)
                        elif e.key in (pygame.K_RIGHT, pygame.K_PERIOD):
                            ui["count"] = min(ui["max_count"],
                                              ui["count"] + 1)
                        elif pygame.K_1 <= e.key <= pygame.K_9:
                            ui["count"] = min(
                                ui["max_count"], e.key - pygame.K_1 + 1)
                        elif e.key == pygame.K_b:
                            cycle_ui_activate(("c_blend",))
                        elif e.key in (pygame.K_UP, pygame.K_DOWN):
                            ui["sel"] = (ui["sel"] +
                                         (1 if e.key == pygame.K_DOWN
                                          else -1)) % 4
                        elif e.key == pygame.K_RETURN:
                            cycle_ui_activate(
                                ("c_insert",) if ui["sel"] == 0 else
                                ("c_fill",) if ui["sel"] == 1 else
                                ("c_replace",) if ui["sel"] == 2 else
                                ("c_back",))
                    else:
                        if e.key in (pygame.K_y, pygame.K_RETURN):
                            cycle_ui_activate(("r_ok",))
                        elif e.key in (pygame.K_n, pygame.K_BACKSPACE):
                            cycle_ui_activate(("r_back",))
                elif (e.type == pygame.MOUSEBUTTONDOWN and e.button == 1):
                    for rect, act in cycle_buttons:
                        if rect.collidepoint(e.pos):
                            cycle_ui_activate(act)
                            break
                continue
            if e.type == pygame.QUIT:
                if _rig_fingerprint(rig) != saved_fp:
                    prompt = "save"
                else:
                    running = False
            elif e.type == pygame.KEYDOWN:
                if e.key in (pygame.K_LSHIFT, pygame.K_RSHIFT):
                    shift_held = True
                elif e.mod & pygame.KMOD_CTRL and e.key in (pygame.K_z, pygame.K_y):
                    if e.key == pygame.K_y or (e.mod & pygame.KMOD_SHIFT):
                        do_redo()
                    else:
                        do_undo()
                elif e.key == pygame.K_SPACE:
                    if state["playing"]:
                        pause()
                    else:
                        start_playing()
                elif e.key == pygame.K_ESCAPE:
                    if _rig_fingerprint(rig) != saved_fp:
                        prompt = "save"
                    else:
                        running = False
                elif e.key == pygame.K_s:
                    save()
                elif e.key == pygame.K_j:
                    tl_action("export_json")
                elif e.key == pygame.K_RETURN and not cycle_mode:
                    tl_action("render_menu")
                elif e.key == pygame.K_r:
                    tl_action("rig")
                elif e.key == pygame.K_g:
                    tl_action("handle_mode")
                elif e.key == pygame.K_h:
                    tl_action("snap")
                elif e.key == pygame.K_i and not cycle_mode:
                    tl_action("cycle_insert")
                elif e.key == pygame.K_m:
                    if SELECTABLE:
                        push_undo()
                        name = SELECTABLE[sel]
                        _, kp = rig.ensure_key(name, t)
                        kp["mirror"] = (0.0 if kp.get("mirror", 0.0) > 0.5
                                        else 1.0)
                elif e.key == pygame.K_v:
                    tl_action("swap_next")
                elif e.key == pygame.K_BACKSPACE:
                    if SELECTABLE:
                        push_undo()
                        name = SELECTABLE[sel]
                        if rig.delete_near(name, t):
                            print(f"deleted key on {name} near {t:.2f}s")
                elif e.key in (pygame.K_LEFT, pygame.K_RIGHT,
                               pygame.K_UP, pygame.K_DOWN):
                    frames = 4 if e.mod & pygame.KMOD_SHIFT else 1
                    step = frames / FPS
                    back = e.key in (pygame.K_LEFT, pygame.K_UP)
                    seek(t - step if back else t + step)
                elif e.key == pygame.K_TAB:
                    if SELECTABLE:
                        sel = (sel - 1 if e.mod & pygame.KMOD_SHIFT
                               else sel + 1) % len(SELECTABLE)
                elif e.key in (pygame.K_COMMA, pygame.K_PERIOD):
                    jump_key(-1 if e.key == pygame.K_COMMA else 1)
                elif e.key == pygame.K_DELETE:
                    tl_action("clear")
                elif e.key == pygame.K_MINUS:
                    tl_action("hips_minus")
                elif e.key == pygame.K_EQUALS:
                    tl_action("hips_plus")
                elif e.key == pygame.K_n and not cycle_mode:
                    tl_action("cycles")
                elif pygame.K_1 <= e.key <= pygame.K_9:
                    idx = e.key - pygame.K_1
                    if cycle_mode:
                        load_preset_into_cycle(idx)
                    else:
                        open_cycle_ui(idx)
                elif e.key in ADJ:
                    if not adj_active:
                        push_undo()
                        adj_active = True
                    held.add(e.key)
            elif e.type == pygame.KEYUP:
                held.discard(e.key)
                if e.key in (pygame.K_LSHIFT, pygame.K_RSHIFT):
                    shift_held = False
                if not held:
                    adj_active = False
            elif e.type == pygame.MOUSEWHEEL and e.pos[1] < CANVAS_H and e.pos[0] < CANVAS_W:
                if "hips" not in rig.keys:
                    continue
                push_undo()
                _, kp = rig.ensure_key("hips", t)
                f = 1.12 if e.y > 0 else 1 / 1.12
                kp["scale"] = min(max(float(kp.get("scale", 1.0)) * f,
                                      0.3), 2.5)
            elif e.type == pygame.MOUSEBUTTONDOWN:
                if e.button == 1 and e.pos[0] >= CANVAS_W:
                    for rect, act in tl_buttons:
                        if rect.collidepoint(e.pos):
                            tl_action(act)
                            break
                elif e.pos[1] > CANVAS_H and e.pos[0] < CANVAS_W:
                    if e.button == 1:
                        frac = (e.pos[0] - tx0) / (tx1 - tx0)
                        seek(frac * duration)
                elif e.button == 1 and e.pos[0] < CANVAS_W:
                    world = rig.compute_world(t)
                    wp = s2w(e.pos)
                    selname = SELECTABLE[sel] if SELECTABLE else None
                    if selname is None:
                        drag.update(bone=None, mode="pan", last=e.pos,
                                    center=None, axis=None)
                    else:
                        joint, rh = bone_handle(world, selname)
                        m = world[selname]["M"]
                        ax, ay = m[0], m[2]
                        norm = math.hypot(ax, ay) or 1.0
                        ax, ay = ax / norm, ay / norm
                        px, py = -ay, ax
                        sc = (joint[0] + px * 90, joint[1] + py * 90)
                        thresh = 10.0 / view.zoom
                        if (handle_state["scale"]
                                and math.hypot(wp[0] - sc[0],
                                               wp[1] - sc[1]) <= thresh):
                            drag.update(bone=selname, mode="scale",
                                        center=joint, axis=(px, py),
                                        last=wp)
                        elif (handle_state["rot"]
                                and math.hypot(wp[0] - rh[0],
                                               wp[1] - rh[1]) <= thresh):
                            drag.update(bone=selname, mode="rot",
                                        center=joint, axis=None, last=wp)
                        else:
                            # same coincident-handle jitter as draw
                            jp = {nm: w2s(bone_origin(world, nm))
                                  for nm in SELECTABLE if nm in world}
                            jit_px = ({} if state["playing"] else
                                      coincident_jitter(
                                          list(jp.items()), 20.0))
                            jit_w = {k: (v[0] / view.zoom,
                                         v[1] / view.zoom)
                                     for k, v in jit_px.items()}
                            hit = pick_bone(
                                wp, world, tol=11.0 / view.zoom,
                                joint_order=list(reversed(SELECTABLE)),
                                joint_nearest=False, jit=jit_w)
                            if hit:
                                sel = SELECTABLE.index(hit)
                                if handle_state["move"]:
                                    drag.update(bone=hit, mode="move",
                                                center=None, axis=None,
                                                last=wp)
                                else:
                                    # IK is always on except in move mode
                                    drag.update(
                                        bone=hit, mode="ik", center=None,
                                        axis=None, last=wp,
                                        ik_from=_ik_effector(world, hit),
                                        ik_start=wp)
                            elif "hips" in rig.keys:
                                drag.update(bone="hips", mode="move",
                                            center=None, axis=None, last=wp)
                            else:
                                drag.update(bone=None, mode="pan",
                                            last=e.pos, center=None,
                                            axis=None)
            elif e.type == pygame.MOUSEMOTION and (drag["bone"] or drag.get("mode") == "pan"):
                world = rig.compute_world(t)
                wp = s2w(e.pos)
                if drag.get("mode") == "pan":
                    view.pan[0] += e.pos[0] - drag["last"][0]
                    view.pan[1] += e.pos[1] - drag["last"][1]
                    drag["last"] = e.pos
                else:
                    if not drag.get("undo_pushed"):
                        push_undo()
                        drag["undo_pushed"] = True
                    name = drag["bone"]
                    if drag["mode"] == "ik":
                        _ik_solve(
                            rig, t, name,
                            (drag["ik_from"][0] + wp[0] - drag["ik_start"][0],
                             drag["ik_from"][1] + wp[1] - drag["ik_start"][1]))
                    else:
                        bone = BONE_BY_NAME[name]
                        _, kp = rig.ensure_key(name, t)
                        if drag["mode"] == "rot":
                            cx, cy = drag["center"]
                            ang = math.degrees(math.atan2(wp[1] - cy,
                                                          wp[0] - cx))
                            parent = bone["parent"]
                            pa = world[parent]["angle"] if parent else 0.0
                            kp["angle"] = round(
                                (ang - pa - bone["a0"] + 180.0) % 360.0
                                - 180.0, 1)
                        elif drag["mode"] == "scale":
                            cx, cy = drag["center"]
                            ax, ay = drag["axis"]
                            d = ((wp[0] - cx) * ax + (wp[1] - cy) * ay)
                            kp["scale"] = min(max(d / 90.0, 0.3), 2.5)
                        else:
                            pm = world_parent_matrix(rig, t, bone)
                            linv = mat_lin_inv(pm)
                            dxw = wp[0] - drag["last"][0]
                            dyw = wp[1] - drag["last"][1]
                            lx, ly = lin_apply(linv, dxw, dyw)
                            kp["dx"] += lx
                            kp["dy"] += ly
                    drag["last"] = wp
            elif e.type == pygame.MOUSEBUTTONUP:
                drag.update(bone=None, mode="move", last=None, center=None)
                drag["undo_pushed"] = False

        # held-key pose adjustments
        if SELECTABLE and held:
            name = SELECTABLE[sel]
            _, kp = rig.ensure_key(name, t)
            for k in held:
                field, rate = ADJ[k]
                kp[field] += rate * dt
                if field == "scale":
                    kp[field] = min(max(kp[field], 0.3), 2.5)

        # ---- draw preview ----
        screen.fill((110,110,110))
        t = playhead()
        surf = render_frame(t, rig, shape_at(t), mouths, parts)
        z = view.zoom
        if abs(z - 1.0) > 1e-4:
            w0, h0 = surf.get_size()
            ssurf = pygame.transform.smoothscale(
                surf, (max(1, round(w0 * z)), max(1, round(h0 * z))))
        else:
            ssurf = surf
        old_clip = screen.get_clip()
        screen.set_clip((0, 0, CANVAS_W, CANVAS_H))
        screen.blit(ssurf, (round(view.pan[0]), round(view.pan[1])))

        def S(p):
            q = w2s(p)
            return (round(q[0]), round(q[1]))

        # bone joints + selected handles
        world = rig.compute_world(t)
        selname = SELECTABLE[sel] if SELECTABLE else None
        jpos = {nm: S(bone_origin(world, nm))
                for nm in SELECTABLE if nm in world}
        jit = ({} if state["playing"]
               else coincident_jitter(list(jpos.items()), 20.0))

        def JP2(name):
            p0 = jpos[name]
            ox, oy = jit.get(name, (0.0, 0.0))
            return (round(p0[0] + ox), round(p0[1] + oy))

        # bone links
        for name in SELECTABLE:
            if name not in jpos:
                continue
            par = BONE_BY_NAME.get(name, {}).get("parent")
            if par in jpos:
                pygame.draw.line(screen, (255, 224, 64),
                                 JP2(par), JP2(name), 3)

        for name in SELECTABLE:
            if name not in jpos:
                continue
            p0 = jpos[name]
            ox, oy = jit.get(name, (0.0, 0.0))
            p = (round(p0[0] + ox), round(p0[1] + oy))
            is_sel = name == selname
            pygame.draw.circle(screen,
                               (255, 255, 255) if is_sel else (255, 0, 255),
                               p, 12 if is_sel else 10, 7 if is_sel else 5)
        if selname is not None:
            joint, rh = bone_handle(world, selname)
            if selname in jpos:
                p0 = jpos[selname]
                ox, oy = jit.get(selname, (0.0, 0.0))
                sj = (round(p0[0] + ox), round(p0[1] + oy))
            else:
                sj = S(joint)
            sr = S(rh)
            if handle_state["scale"]:
                m = world[selname]["M"]
                ax, ay = m[0], m[2]
                norm = math.hypot(ax, ay) or 1.0
                px, py = -ay / norm, ax / norm
                sc = (joint[0] + px * 90, joint[1] + py * 90)
                ssc = S(sc)
                pygame.draw.line(screen, (90, 230, 90), sj, ssc, 4)
                pygame.draw.circle(screen, (90, 230, 90), ssc, 6, 4)
            if handle_state["rot"]:
                pygame.draw.line(screen, (255, 0, 80), sj, sr, 4)
                pygame.draw.circle(screen, (255, 0, 80), sr, 6, 4)
            if handle_state["move"]:
                pygame.draw.rect(screen, (0, 155, 255),
                                 (sj[0] - 8, sj[1] - 8, 16, 16), 5)
        screen.set_clip(old_clip)

        # ---- timeline ----
        pygame.draw.rect(screen, (45, 45, 45), (0, CANVAS_H, CANVAS_W, TL_H))
        pygame.draw.line(screen, (110, 110, 110), (tx0, CANVAS_H + 16),
                         (tx1, CANVAS_H + 16), 2)
        for bi, name in enumerate(SELECTABLE):
            col = BONE_COLORS[bi % len(BONE_COLORS)]
            is_sel = name == selname
            for kt, _ in rig.keys[name]:
                x = to_x(kt)
                if is_sel:
                    pygame.draw.polygon(screen, col,
                                        [(x, CANVAS_H + 20), (x + 5, CANVAS_H + 28),
                                         (x, CANVAS_H + 36), (x - 5, CANVAS_H + 28)])
                else:
                    pygame.draw.line(screen, col, (x, CANVAS_H + 24),
                                     (x, CANVAS_H + 34), 2)
        pygame.draw.line(screen, (255, 255, 255), (to_x(t), CANVAS_H + 12),
                         (to_x(t), CANVAS_H + 44), 2)

        if selname is not None:
            pose = rig.pose(selname, t)
            vi = max(0, int(pose.get("variant", 0.0) + 0.5))
            vtxt = (f" var={_variant_label(selname, vi)}"
                    if _variant_list(selname) or vi else "")
            info_txt = (f"{t:5.2f}s / {duration:5.2f}s  "
                        f"fps={clock.get_fps():.0f}  "
                        f"bone={selname}  dx={pose['dx']:6.1f} "
                        f"dy={pose['dy']:6.1f} ang={pose['angle']:6.1f} "
                        f"scale={pose['scale']:.2f} \n"
                        f"mir={int(pose.get('mirror', 0.0) > 0.5)}"
                        f"{vtxt}")
            screen.blit(font.render(info_txt, True, (200, 200, 200)),
                        (6, 4))
        else:
            screen.blit(font.render(
                f"{t:5.2f}s / {duration:5.2f}s  fps={clock.get_fps():.0f}  "
                "(empty rig - press R)", True, (200, 200, 200)), (6, 4))
        draw_tl_panel()
        if render_menu:
            render_buttons.clear()
            w = 460
            h = 44 + len(EXPORT_ITEMS) * 42 + 34
            bx = CANVAS_W // 2 - w // 2
            by = CANVAS_H // 2 - h // 2
            pygame.draw.rect(screen, (18, 18, 22),
                             (bx, by, w, h), border_radius=8)
            pygame.draw.rect(screen, (90, 100, 115),
                             (bx, by, w, h), 1, border_radius=8)
            screen.blit(font.render("render", True, (230, 230, 230)),
                        (bx + 16, by + 10))
            y = by + 38
            for i, (name, desc, _kind, _tag) in enumerate(EXPORT_ITEMS):
                rect = pygame.Rect(bx + 12, y, w - 24, 36)
                sel_row = i == render_sel
                pygame.draw.rect(
                    screen, (52, 96, 58) if sel_row else (45, 48, 55),
                    rect, border_radius=5)
                pygame.draw.rect(
                    screen, (110, 190, 110) if sel_row
                    else (90, 100, 115), rect, 1, border_radius=5)
                screen.blit(small.render(name, True, (230, 230, 230)),
                            (rect.x + 12, rect.y + 3))
                screen.blit(small.render(desc, True, (140, 140, 140)),
                            (rect.x + 12, rect.y + 20))
                render_buttons.append((rect, ("run", i)))
                y += 42
            screen.blit(small.render(
                "[UP/DOWN] select - [ENTER] render - [ESC] back",
                True, (150, 150, 150)), (bx + 16, by + h - 24))
        if cycle_ui:
            cycle_buttons.clear()
            ui = cycle_ui
            w = 400
            if ui["phase"] == "slot":
                rows = min(len(ui["slots"]), ui["vis"])
            else:
                rows = 5 if ui["phase"] == "count" else 2
            h = 58 + rows * 38 + (44 if ui["phase"] == "count" else 0) + 26
            bx = CANVAS_W // 2 - w // 2
            by = CANVAS_H // 2 - h // 2
            pygame.draw.rect(screen, (18, 18, 22),
                             (bx, by, w, h), border_radius=8)
            pygame.draw.rect(screen, (90, 100, 115),
                             (bx, by, w, h), 1, border_radius=8)
            if ui["phase"] == "slot":
                title = f"insert cycle at {playhead():.2f}s"
            elif ui["phase"] == "count":
                title = f"cycle '{ui.get('name', '')}'"
            else:
                title = "replace whole timeline?"
            screen.blit(font.render(title, True, (230, 230, 230)),
                        (bx + 16, by + 10))
            y = by + 40
            if ui["phase"] == "slot":
                shown = ui["slots"][ui["scroll"]:
                                      ui["scroll"] + ui["vis"]]
                for j, (sidx, name, period) in enumerate(shown):
                    i = ui["scroll"] + j
                    rect = pygame.Rect(bx + 12, y, w - 24, 34)
                    on = i == ui["sel"]
                    pygame.draw.rect(screen,
                                     (52, 96, 58) if on else (45, 48, 55),
                                     rect, border_radius=5)
                    pygame.draw.rect(screen,
                                     (110, 190, 110) if on
                                     else (90, 100, 115), rect, 1,
                                     border_radius=5)
                    screen.blit(
                        small.render(f"{sidx + 1}. {name} — "
                                     f"{period:.2f}s", True,
                                     (230, 230, 230)),
                        (rect.x + 12, rect.y + 9))
                    cycle_buttons.append((rect, ("pick", sidx, name)))
                    y += 38
                hint = "[UP/DOWN] select - [ENTER] next - [ESC] back"
                if len(ui["slots"]) > ui["vis"]:
                    hint += (f"  ·  {ui['scroll'] + 1}-"
                             f"{ui['scroll'] + len(shown)} of "
                             f"{len(ui['slots'])}")
                screen.blit(small.render(hint, True, (150, 150, 150)),
                            (bx + 16, by + h - 22))
            elif ui["phase"] == "count":
                # count stepper
                minus = pygame.Rect(bx + 12, y, 40, 30)
                plus = pygame.Rect(bx + w - 52, y, 40, 30)
                for r, d in ((minus, -1), (plus, 1)):
                    pygame.draw.rect(screen, (45, 48, 55), r,
                                     border_radius=5)
                    pygame.draw.rect(screen, (90, 100, 115), r, 1,
                                     border_radius=5)
                    glyph = small.render("-" if d < 0 else "+", True,
                                         (230, 230, 230))
                    screen.blit(glyph, (r.centerx - glyph.get_width() // 2,
                                         r.centery - glyph.get_height() // 2))
                    cycle_buttons.append((r, ("c_adj", d)))
                ct = small.render(f"count: {ui['count']}", True,
                                  (230, 230, 230))
                screen.blit(ct, (bx + w // 2 - ct.get_width() // 2,
                                 y + 7))
                y += 44
                c_labels = (f"insert {ui['count']} cycle"
                            + ("s" if ui["count"] != 1 else "") + " here",
                            f"fill rest of timeline "
                            f"({ui['max_count']}x)",
                            "replace whole timeline", "back")
                c_acts = (("c_insert",), ("c_fill",), ("c_replace",),
                          ("c_back",))
                for i, (lab, act) in enumerate(zip(c_labels, c_acts)):
                    rect = pygame.Rect(bx + 12, y, w - 24, 32)
                    on = i == ui["sel"]
                    pygame.draw.rect(screen,
                                     (52, 96, 58) if on else (45, 48, 55),
                                     rect, border_radius=5)
                    pygame.draw.rect(screen,
                                     (110, 190, 110) if on
                                     else (90, 100, 115), rect, 1,
                                     border_radius=5)
                    screen.blit(small.render(lab, True, (230, 230, 230)),
                                (rect.x + 12, rect.y + 8))
                    cycle_buttons.append((rect, act))
                    y += 38
                # blend/replace toggle (not part of [UP/DOWN] nav)
                brect = pygame.Rect(bx + 12, y, w - 24, 32)
                pygame.draw.rect(screen, (45, 48, 55), brect,
                                 border_radius=5)
                pygame.draw.rect(screen, (90, 100, 115), brect, 1,
                                 border_radius=5)
                blab = ("blend: keep other bones' keys [B]" if ui["blend"]
                        else "replace: wipe span on all bones [B]")
                screen.blit(small.render(blab, True, (230, 230, 230)),
                            (brect.x + 12, brect.y + 8))
                cycle_buttons.append((brect, ("c_blend",)))
                y += 38
                screen.blit(small.render(
                    "[<][>] count - [1-9] set - [B] blend - "
                    "[ENTER] ok - [ESC] back", True, (150, 150, 150)),
                    (bx + 16, by + h - 22))
            else:
                screen.blit(small.render(
                    f"all keys will be replaced by '{ui.get('name', '')}'",
                    True, (220, 170, 120)), (bx + 16, y))
                y += 26
                for i, (lab, act) in enumerate(
                        (("yes — replace all", ("r_ok",)),
                         ("back", ("r_back",)))):
                    rect = pygame.Rect(bx + 12, y, w - 24, 32)
                    on = i == ui["sel"]
                    pygame.draw.rect(screen,
                                     (52, 96, 58) if on else (45, 48, 55),
                                     rect, border_radius=5)
                    pygame.draw.rect(screen,
                                     (110, 190, 110) if on
                                     else (90, 100, 115), rect, 1,
                                     border_radius=5)
                    screen.blit(small.render(lab, True, (230, 230, 230)),
                                (rect.x + 12, rect.y + 8))
                    cycle_buttons.append((rect, act))
                    y += 38
                screen.blit(small.render(
                    "[Y/ENTER] confirm - [N/ESC] back",
                    True, (150, 150, 150)), (bx + 16, by + h - 22))
        if prompt is not None:
            if isinstance(prompt, tuple) and prompt[0] == "audio_pick":
                names = [os.path.basename(p) for p in prompt[1]]
                lines = ["choose audio:"] + [
                    f"[{i + 1}] {n}" for i, n in enumerate(names)]
                lines.append("[ESC] none - run silent")
                wmax = max(small.size(l)[0] for l in lines)
                bh = 14 + 16 * len(lines)
                bx = CANVAS_W // 2 - wmax // 2 - 14
                by = CANVAS_H // 2 - bh // 2
                pygame.draw.rect(screen, (20, 20, 20),
                                 (bx, by, wmax + 28, bh), border_radius=6)
                for i, l in enumerate(lines):
                    screen.blit(small.render(l, True, (230, 230, 230)),
                                (bx + 14, by + 8 + i * 16))
            else:
                txt = ("save cycle?" if cycle_mode else "save rig?")
                txt += " [Y]es [N]o [ESC]cancel"
                tw = small.size(txt)[0]
                pygame.draw.rect(screen, (20, 20, 20),
                                 (CANVAS_W // 2 - tw // 2 - 14,
                                  CANVAS_H // 2 - 26,
                                  tw + 28, 52), border_radius=6)
                screen.blit(small.render(txt, True, (230, 230, 230)),
                            (CANVAS_W // 2 - tw // 2, CANVAS_H // 2 - 8))
        if audio_job is not None:
            dots = "." * (pygame.time.get_ticks() // 300 % 4)
            txt = f"analyzing audio with rhubarb{dots}"
            tw = small.size(txt)[0]
            pygame.draw.rect(screen, (20, 20, 20),
                             (CANVAS_W // 2 - tw // 2 - 14,
                              CANVAS_H // 2 - 26, tw + 28, 52),
                             border_radius=6)
            screen.blit(small.render(txt, True, (230, 230, 230)),
                        (CANVAS_W // 2 - tw // 2, CANVAS_H // 2 - 8))
        pygame.display.flip()

    if not cycle_mode:
        pygame.quit()
        return result["keys"]
    return result["keys"], result.get("period")


__all__ = ["run_editor"]
