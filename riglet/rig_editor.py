"""Rig assembly editor: build the puppet from PNG parts and joints.

Edits config["nodes"] — each node is a joint (parent, x, y, a0) with an
optional "part" sprite (image, pivot, scale, angle, mirror, limb). Node list
order is the default draw order; config["render_order"] can override it.
"""

import json
import math
import os

import pygame

from .pg_render import (
    load_mouths_pg, load_one_part, load_parts_pg, part_src_to_local,
    render_frame,
)
from .config import load_config, save_config
from .editor_view import View
from . import paths
from .paths import CANVAS_H, CANVAS_W
from .rig import (
    BONE_BY_NAME, BONES, PAINT_ORDER, Rig, apply_rig_config, bone_handle,
    bone_origin, coincident_jitter, lin_apply, mat_apply, mat_inv,
    mat_lin_inv,
)
from .std_rig import build_standard_rig

W = CANVAS_W + 200
H = CANVAS_H + 48
PANEL_X = CANVAS_W
IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _fingerprint(cfg):
    return json.dumps(cfg.get("nodes", []), sort_keys=True)


def _png_files():
    try:
        return sorted(f for f in os.listdir(paths.PART_DIR) if f.endswith(".png"))
    except OSError:
        return []


def _mouth_sets():
    """[(name, dir)] mouth sets — 'default' for flat mouths/, then subdirs."""
    d = paths.MOUTH_DIR
    if not os.path.isdir(d):
        return []
    try:
        entries = sorted(os.listdir(d))
    except OSError:
        return []
    out = []
    if any(f.endswith(".png") for f in entries):
        out.append(("default", d))
    for sub in entries:
        sd = os.path.join(d, sub)
        if os.path.isdir(sd):
            try:
                if any(f.endswith(".png") for f in os.listdir(sd)):
                    out.append((sub, sd))
            except OSError:
                pass
    return out


def _mouth_files(ms=None):
    """(dir, [png basenames]) for one mouth set (default sorts first)."""
    for name, d in _mouth_sets():
        if ms in (None, "", name):
            try:
                files = sorted(f for f in os.listdir(d)
                               if f.endswith(".png"))
            except OSError:
                files = []
            return d, files
    return paths.MOUTH_DIR, []


def _mouth_pngs():
    """One representative 'set/file.png' relpath per mouth set — the
    picker only needs a placeholder image; visemes come from mouths/."""
    out = []
    for name, d in _mouth_sets():
        try:
            files = sorted(f for f in os.listdir(d) if f.endswith(".png"))
        except OSError:
            continue
        if files:
            rel = files[0] if name == "default" else f"{name}/{files[0]}"
            out.append(rel.replace(os.sep, "/"))
    return out


def _is_mouth_node(n):
    p = n.get("part") or {}
    return bool(p.get("mouth_set")) or n.get("role") == "mouth"

def run_rig_editor(screen=None):
    import pygame

    if screen is None:
        pygame.init()
        screen = pygame.display.set_mode((W, H))
        pygame.display.set_caption(f"riglet - {paths.project_title()} · rig")
    clock = pygame.time.Clock()
    small = pygame.font.SysFont("monospace", 11)

    cfg = load_config()
    saved_fp = _fingerprint(cfg)
    if not isinstance(cfg.get("nodes"), list):
        # legacy config without nodes: seed from the live skeleton
        cfg["nodes"] = [{k: b[k] for k in
                         ("name", "parent", "x", "y", "a0", "role", "part")
                         if k in b} for b in BONES]
    nodes = cfg["nodes"]
    cfg.setdefault("render_order", [n["name"] for n in nodes])

    sel = 0
    scroll = 0
    png_scroll = 0
    panel_tab = "nodes"
    pivot_mode = False
    parts = None
    rig = Rig()
    view = View()
    w2s = view.w2s
    s2w = view.s2w
    buttons = []
    prompt = None
    running = True
    drag = {"mode": None, "last": None}

    try:
        mouths = load_mouths_pg()
    except OSError:
        mouths = {}

    def rebuild_skeleton():
        nonlocal rig
        apply_rig_config(cfg)
        rig = Rig()

    def rebuild_parts():
        nonlocal parts
        parts = load_parts_pg(cfg)

    def rebuild():
        rebuild_skeleton()
        rebuild_parts()

    def rebuild_one_part(name):
        n = next((x for x in nodes if x.get("name") == name), None)
        if n is None or parts is None:
            return
        entry = load_one_part(n)
        if entry is None:
            parts.pop(name, None)
        else:
            parts[name] = entry

    def sel_node():
        return nodes[sel] if 0 <= sel < len(nodes) else None

    def _png_entries():
        """[(file, has_secondary)] — base part images only. Variant,
        closed and bone-specific files are hidden; has_secondary marks
        files that own variant/closed art (shown with '*' in the picker)."""
        files = _png_files()
        stems = {}
        for f in files:
            stems.setdefault(os.path.splitext(f)[0], f)
        node_img = {}
        for n in nodes:
            if _is_mouth_node(n):
                continue
            img = (n.get("part") or {}).get("image")
            if img:
                node_img[n.get("name")] = img
        hidden, owners = set(), set()
        for f in files:
            stem = os.path.splitext(f)[0]
            # closed counterpart of this file
            for cand in (stem.replace("open", "closed", 1),
                         stem + "_closed"):
                cf = stems.get(cand)
                if cf and cf != f:
                    hidden.add(cf)
                    owners.add(f)
            # shared-stem variants (<base_stem>_<label>)
            pref = stem + "_"
            for s2, f2 in stems.items():
                if s2 != stem and s2.startswith(pref):
                    hidden.add(f2)
                    owners.add(f)
            # bone-specific variants (<node>_<label>) owned by node image
            for bn, bimg in node_img.items():
                if bn and stem.startswith(bn + "_"):
                    hidden.add(f)
                    owners.add(bimg)
        return [(f, f in owners) for f in files if f not in hidden]

    def world_mats():
        return rig.compute_world(0.0)

    def parent_world_mat(n):
        w = world_mats()
        if n and n.get("parent") in w:
            return w[n["parent"]]["M"]
        return IDENT

    def world_to_parent_local(n, wx, wy):
        return mat_apply(mat_inv(parent_world_mat(n)), wx, wy)

    def mk_part(image, src_dir):
        iw, ih = pygame.image.load(os.path.join(src_dir, image)).get_size()
        return {"image": image,
                "pivot": [round(iw / 2, 1), round(ih / 2, 1)],
                "scale": 0.3, "angle": 0.0,
                "mirror": False, "limb": False}

    def imageless(n):
        return n is not None and not (n.get("part") or {}).get("image")

    def assign_part(n, image, src_dir, mouth=False):
        """Give an existing joint a sprite instead of creating a node."""
        n["part"] = mk_part(image, src_dir)
        if mouth:
            n["role"] = "mouth"
        rebuild_one_part(n["name"])

    def add_node(image=None, src_dir=None, mouth=False):
        nonlocal sel
        src_dir = src_dir or paths.PART_DIR
        base = sel_node()
        name = f"node{len(nodes) + 1}"
        while any(n.get("name") == name for n in nodes):
            name += "x"
        parent = base["name"] if base else None
        if base:
            w = world_mats()
            jw = (bone_origin(w, base["name"])
                  if base["name"] in w else (CANVAS_W / 2, CANVAS_H / 2))
        else:
            jw = (CANVAS_W / 2, CANVAS_H / 2)
        lx, ly = world_to_parent_local({"parent": parent}, *jw)
        lx += 24.0  # nudge off the parent joint so the new node is visible
        new = {"name": name, "parent": parent,
               "x": round(lx, 1), "y": round(ly, 1), "a0": 0.0}
        if image:
            new["part"] = mk_part(image, src_dir)
            if mouth:
                new["role"] = "mouth"
        idx = len(nodes)
        if parent:
            for i, n in enumerate(nodes):
                if n.get("name") == parent:
                    idx = i + 1
                    break
        nodes.insert(idx, new)
        order = cfg["render_order"]
        if name not in order:
            order.insert(min(idx, len(order)), name)
        sel = next(i for i, x in enumerate(nodes) if x is new)
        rebuild()

    def del_node():
        nonlocal sel
        n = sel_node()
        if not n:
            return
        pname, name = n.get("parent"), n["name"]
        nodes[:] = [x for x in nodes if x is not n]
        for x in nodes:
            if x.get("parent") == name:
                x["parent"] = pname
        cfg["render_order"] = [x for x in cfg["render_order"] if x != name]
        sel = max(0, min(sel, len(nodes) - 1))
        rebuild()

    def cycle_parent(d):
        n = sel_node()
        if not n:
            return
        choices = [None] + [x["name"] for x in nodes
                            if x["name"] != n["name"]]
        try:
            i = choices.index(n.get("parent"))
        except ValueError:
            i = 0
        n["parent"] = choices[(i + d) % len(choices)]
        rebuild_skeleton()

    ROLES = ("", "eye", "mouth")

    def cycle_role(d):
        n = sel_node()
        if not n:
            return
        try:
            i = ROLES.index(n.get("role") or "")
        except ValueError:
            i = 0
        n["role"] = ROLES[(i + d) % len(ROLES)]
        rebuild_skeleton()

    def set_image(d):
        n = sel_node()
        if not n:
            return
        p = n.get("part") or {}
        mouth = _is_mouth_node(n)
        if mouth:
            # mouth images are paths relative to mouths/ ("set/A.png");
            # cycle within the node's current set
            cur = (p.get("image") or "").replace("\\", "/")
            setname = (cur.split("/", 1)[0] if "/" in cur
                       else p.get("mouth_set") or None)
            known = {name for name, _ in _mouth_sets()}
            if setname not in known:
                s0 = _mouth_sets()
                setname = s0[0][0] if s0 else None
            md, files = _mouth_files(setname)
            base = cur.split("/", 1)[1] if "/" in cur else cur
            files = [""] + files
            try:
                i = files.index(base)
            except ValueError:
                i = 0
            img = files[(i + d) % len(files)]
            if img and setname != "default":
                img = f"{setname}/{img}"
            src = paths.MOUTH_DIR
        else:
            files = [""] + [f for f, _ in _png_entries()]
            try:
                i = files.index(p.get("image", ""))
            except ValueError:
                i = 0
            img = files[(i + d) % len(files)]
            src = paths.PART_DIR
        if imageless(n) and img:
            assign_part(n, img, src, mouth=mouth)
            return
        n.setdefault("part", {})["image"] = img
        rebuild_one_part(n["name"])

    def order_step(d):
        n = sel_node()
        order = cfg["render_order"]
        if not n or n["name"] not in order:
            return
        i = order.index(n["name"])
        j = i + d
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
            rebuild()

    def do_action(act):
        nonlocal sel, pivot_mode, prompt, running, scroll, png_scroll
        nonlocal panel_tab, saved_fp
        kind = act[0]
        if kind == "select":
            sel = act[1]
        elif kind == "tab":
            panel_tab = act[1]
        elif kind == "scroll":
            if panel_tab == "images":
                n_png = (len(_png_entries()) + len(_mouth_pngs()))
                png_scroll = max(0, min(png_scroll + act[1],
                                        max(0, n_png - VISIBLE)))
            else:
                scroll = max(0, min(scroll + act[1],
                                    max(0, len(nodes) - VISIBLE)))
        elif kind == "add_joint":
            add_node()
        elif kind == "add_png":
            n = sel_node()
            if imageless(n):
                assign_part(n, act[1], paths.PART_DIR)
            else:
                add_node(act[1])
        elif kind == "add_mouth":
            # act[1] is a mouths/-relative path ("set/A.png" or "A.png")
            n = sel_node()
            if imageless(n):
                assign_part(n, act[1], paths.MOUTH_DIR, mouth=True)
            else:
                add_node(act[1], paths.MOUTH_DIR, mouth=True)
        elif kind == "del":
            del_node()
        elif kind == "parent":
            cycle_parent(act[1])
        elif kind == "role":
            cycle_role(act[1])
        elif kind == "image":
            set_image(act[1])
        elif kind == "order":
            order_step(act[1])
        elif kind == "pivot_mode":
            pivot_mode = not pivot_mode
        elif kind == "step":
            n = sel_node()
            if not n:
                return
            scope, field = act[1], act[2]
            delta = act[3]
            if (len(act) > 4
                    and pygame.key.get_mods() & pygame.KMOD_SHIFT):
                delta = act[4]
            target = n if scope == "node" else n.setdefault("part", {})
            if field in ("pivotx", "pivy"):
                pv = list(target.get("pivot") or [0.0, 0.0])
                idx = 0 if field == "pivotx" else 1
                pv[idx] = round(float(pv[idx]) + delta, 1)
                target["pivot"] = pv
            elif field in ("mirror", "limb") \
                    or isinstance(target.get(field), bool):
                target[field] = not target.get(field)
            else:
                target[field] = round(float(target.get(field, 0.0))
                                      + delta, 3)
            (rebuild_skeleton if scope == "node"
             else lambda: rebuild_one_part(n["name"]))()
        elif kind == "clear_all":
            prompt = ("confirm", "clear all nodes", ("do_clear_all",))
        elif kind == "do_clear_all":
            nodes[:] = []
            cfg["render_order"][:] = []
            sel = scroll = png_scroll = 0
            rebuild()
        elif kind == "standard_rig":
            prompt = ("confirm", "replace rig with standard model",
                      ("do_standard",))
        elif kind == "do_standard":
            nodes[:] = build_standard_rig(set(_png_files()))
            cfg["render_order"][:] = [n["name"] for n in nodes]
            sel = scroll = png_scroll = 0
            rebuild()
        elif kind == "save":
            save_config(cfg)
            saved_fp = _fingerprint(cfg)
        elif kind == "back":
            if _fingerprint(cfg) != saved_fp:
                prompt = "save"
            else:
                running = False

    # ---- panel ----
    ROW_H = 22
    LIST_TOP = 44
    VISIBLE = 9

    def draw_panel():
        del buttons[:]
        pygame.draw.rect(screen, (35, 38, 44),
                         (PANEL_X, 0, 200, CANVAS_H + 48))

        def part_missing(p):
            img = (p or {}).get("image")
            if not img:
                return False
            if os.path.exists(os.path.join(paths.PART_DIR, img)):
                return False
            if "/" in img.replace("\\", "/"):
                # mouths/-relative path ("set/A.png")
                return not os.path.exists(
                    os.path.join(paths.MOUTH_DIR, img))
            md, _ = _mouth_files(p.get("mouth_set"))
            return not os.path.exists(os.path.join(md, img))

        # tab bar: node list vs png picker
        for ti, (label, tab) in enumerate((("nodes", "nodes"),
                                           ("images", "images"))):
            rect = pygame.Rect(PANEL_X + 8 + ti * 92, 10, 88, 20)
            color = (60, 70, 90) if panel_tab == tab else (45, 48, 55)
            pygame.draw.rect(screen, color, rect, border_radius=3)
            pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                             border_radius=3)
            ts = small.render(label, True, (215, 215, 215))
            screen.blit(ts, (rect.centerx - ts.get_width() // 2,
                             rect.centery - ts.get_height() // 2))
            buttons.append((rect, ("tab", tab)))

        y = LIST_TOP - 8
        if panel_tab == "nodes":
            for i in range(scroll, min(len(nodes), scroll + VISIBLE)):
                n = nodes[i]
                rect = pygame.Rect(PANEL_X + 8, y, 184, ROW_H - 3)
                if i == sel:
                    pygame.draw.rect(screen, (60, 70, 90), rect,
                                     border_radius=3)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=3)
                img = (n.get("part") or {}).get("image") or "-"
                par = n.get("parent") or "root"
                missing = part_missing(n.get("part"))
                tcol = (240, 120, 120) if missing else (225, 225, 225)
                screen.blit(small.render(
                    f"{n.get('name','?')} <{par}> {img}", True, tcol),
                    (rect.x + 6, rect.centery - 6))
                buttons.append((rect, ("select", i)))
                y += ROW_H
            if len(nodes) > VISIBLE:
                screen.blit(small.render(
                    f"{scroll + 1}-{min(len(nodes), scroll + VISIBLE)}"
                    f"/{len(nodes)}", True, (120, 120, 120)),
                    (PANEL_X + 12, y + 2))
                y += 14
        else:
            entries = ([("png", f, star) for f, star in _png_entries()]
                       + [("mouth", f, False) for f in _mouth_pngs()])
            for i in range(png_scroll,
                           min(len(entries), png_scroll + VISIBLE)):
                kind_e, val, star = entries[i]
                if kind_e == "png":
                    used = any((n.get("part") or {}).get("image") == val
                               and not _is_mouth_node(n) for n in nodes)
                    label = val + ("*" if star else "")
                    act = ("add_png", val)
                else:
                    used = any((n.get("part") or {}).get("image") == val
                               and _is_mouth_node(n) for n in nodes)
                    label = f"mouths/{val}"
                    act = ("add_mouth", val)
                rect = pygame.Rect(PANEL_X + 8, y, 184, ROW_H - 3)
                pygame.draw.rect(screen, (45, 48, 55), rect,
                                 border_radius=3)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=3)
                screen.blit(small.render(
                    label + ("  *" if used else ""), True,
                    (200, 200, 200) if used else (170, 170, 170)),
                    (rect.x + 6, rect.centery - 6))
                buttons.append((rect, act))
                y += ROW_H
            if len(entries) > VISIBLE:
                screen.blit(small.render(
                    f"{png_scroll + 1}-{min(len(entries), png_scroll + VISIBLE)}"
                    f"/{len(entries)}", True, (120, 120, 120)),
                    (PANEL_X + 12, y + 2))
                y += 14

        n = sel_node()
        py = y + 10

        def full_row(label, act, color=(45, 48, 55)):
            nonlocal py
            rect = pygame.Rect(PANEL_X + 12, py, 176, 24)
            pygame.draw.rect(screen, color, rect, border_radius=3)
            pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                             border_radius=3)
            ts = small.render(label, True, (215, 215, 215))
            screen.blit(ts, (rect.centerx - ts.get_width() // 2,
                             rect.centery - ts.get_height() // 2))
            buttons.append((rect, act))
            py += 28

        def step_row(label, scope, field, coarse, fine):
            nonlocal py
            rect = pygame.Rect(PANEL_X + 12, py, 176, 24)
            pygame.draw.rect(screen, (45, 48, 55), rect, border_radius=3)
            pygame.draw.line(screen, (90, 100, 115),
                             (rect.centerx, rect.y + 3),
                             (rect.centerx, rect.bottom - 3), 1)
            ts = small.render(label, True, (215, 215, 215))
            screen.blit(ts, (rect.centerx - ts.get_width() // 2,
                             rect.centery - ts.get_height() // 2))
            hl = rect.w // 2
            buttons.append((pygame.Rect(rect.x, rect.y, hl, rect.h),
                            ("step", scope, field, -coarse, -fine)))
            buttons.append((pygame.Rect(rect.centerx, rect.y,
                                        rect.w - hl, rect.h),
                            ("step", scope, field, coarse, fine)))
            py += 28

        def order_row():
            nonlocal py
            rect = pygame.Rect(PANEL_X + 12, py, 176, 24)
            pygame.draw.rect(screen, (45, 48, 55), rect, border_radius=3)
            pygame.draw.line(screen, (90, 100, 115),
                             (rect.centerx, rect.y + 3),
                             (rect.centerx, rect.bottom - 3), 1)
            order = cfg["render_order"]
            i = (order.index(n["name"]) + 1
                 if n and n["name"] in order else 0)
            ts = small.render(f"order {i}/{len(order)}", True,
                              (215, 215, 215))
            screen.blit(ts, (rect.centerx - ts.get_width() // 2,
                             rect.centery - ts.get_height() // 2))
            hl = rect.w // 2
            buttons.append((pygame.Rect(rect.x, rect.y, hl, rect.h),
                            ("order", -1)))
            buttons.append((pygame.Rect(rect.centerx, rect.y,
                                        rect.w - hl, rect.h),
                            ("order", 1)))
            py += 28

        if not n:
            screen.blit(small.render("(no nodes)", True, (120, 120, 120)),
                        (PANEL_X + 12, py))
            py += 20
        else:
            screen.blit(small.render(n.get("name", "?"), True,
                                     (220, 220, 220)), (PANEL_X + 12, py))
            py += 24
            full_row(f"parent: {n.get('parent') or 'root'}", ("parent", 1))
            full_row(f"role: {n.get('role') or 'part'}", ("role", 1))
            step_row(f"x = {float(n.get('x', 0.0)):.1f}", "node", "x",
                     10.0, 1.0)
            step_row(f"y = {float(n.get('y', 0.0)):.1f}", "node", "y",
                     10.0, 1.0)
            step_row(f"a0 = {float(n.get('a0', 0.0)):.1f}", "node", "a0",
                     10.0, 1.0)
            order_row()
            has_part = "part" in n
            if has_part:
                p = n["part"]
                pimg = p.get("image") or ""
                if _is_mouth_node(n):
                    pimg = f"mouths/{pimg}" if pimg else ""
                plabel = (f"image: {pimg or '(none)'}"
                          + (" (missing)" if part_missing(p) else ""))
                full_row(plabel, ("image", 1))
                step_row(f"scale = {float(p.get('scale', 1.0)):.2f}",
                         "part", "scale", 0.1, 0.01)
                pv = p.get("pivot") or [0.0, 0.0]
                step_row(f"piv x = {float(pv[0]):.1f}", "part", "pivotx",
                         10.0, 1.0)
                step_row(f"piv y = {float(pv[1]):.1f}", "part", "pivy",
                         10.0, 1.0)
                full_row(f"mirror: {'on' if p.get('mirror') else 'off'}",
                         ("step", "part", "mirror", 0, 0))
            else:
                full_row("image: (none)", ("image", 1))
        for label, act in (("add joint", ("add_joint",)),
                           ("delete", ("del",)),
                           ("clear all", ("clear_all",)),
                           ("standard rig", ("standard_rig",)),
                           ("pivot drag [P]", ("pivot_mode",)),
                           ("save [S]", ("save",)),
                           ("back [ESC]", ("back",))):
            if act[0] == "pivot_mode":
                label = f"pivot drag [{'ON' if pivot_mode else 'off'}]"
            color = ((115, 70, 70) if act[0] in ("del", "clear_all")
                     else (60, 110, 90) if act[0] == "standard_rig"
                     else (45, 100, 215) if act[0] == "back"
                     else (55, 105, 105) if act[0] == "save"
                     else (185, 145, 45) if act[0] == "pivot_mode"
                          and pivot_mode
                     else (70, 90, 140) if act[0] == "pivot_mode"
                     else (55, 65, 80))
            full_row(label, act, color)

    rebuild()
    while running:
        clock.tick(30)

        for e in pygame.event.get():
            if prompt is not None:
                if e.type == pygame.QUIT:
                    running = False
                    prompt = None
                elif e.type == pygame.KEYDOWN:
                    if e.key == pygame.K_y:
                        if isinstance(prompt, tuple):
                            do_action(prompt[2])
                            prompt = None
                        else:
                            save_config(cfg)
                            saved_fp = _fingerprint(cfg)
                            running = False
                            prompt = None
                    elif e.key == pygame.K_n:
                        if not isinstance(prompt, tuple):
                            running = False
                        prompt = None
                    elif e.key == pygame.K_ESCAPE:
                        prompt = None
                continue
            if e.type == pygame.QUIT:
                if _fingerprint(cfg) != saved_fp:
                    prompt = "save"
                else:
                    running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    if _fingerprint(cfg) != saved_fp:
                        prompt = "save"
                    else:
                        running = False
                elif e.key == pygame.K_s:
                    do_action(("save",))
                elif e.key == pygame.K_DELETE:
                    do_action(("del",))
                elif e.key == pygame.K_p:
                    do_action(("pivot_mode",))
                elif e.key in (pygame.K_UP, pygame.K_DOWN):
                    sel = max(0, min(sel + (-1 if e.key == pygame.K_UP else 1),
                                     len(nodes) - 1))
                elif e.key in (pygame.K_LEFT, pygame.K_RIGHT):
                    order_step(-1 if e.key == pygame.K_LEFT else 1)
            elif e.type == pygame.MOUSEWHEEL:
                if e.pos[0] >= PANEL_X:
                    do_action(("scroll", -1 if e.y > 0 else 1))
                elif e.pos[1] < CANVAS_H:
                    view.zoom_at(e.pos, 1.15 if e.y > 0 else 1 / 1.15)
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                if e.pos[0] >= PANEL_X:
                    for rect, act in buttons:
                        if rect.collidepoint(e.pos):
                            do_action(act)
                            break
                elif e.pos[1] < CANVAS_H:
                    wp = s2w(e.pos)
                    w = world_mats()
                    # same coincident-handle jitter as the draw pass
                    jp = {nm: w2s(bone_origin(w, nm))
                          for nm in (n.get("name") for n in nodes)
                          if nm in w}
                    jit_px = coincident_jitter(list(jp.items()), 22.0)
                    jit_w = {k: (v[0] / view.zoom, v[1] / view.zoom)
                             for k, v in jit_px.items()}
                    n = sel_node()
                    rot_hit = False
                    if not pivot_mode and n and n["name"] in w:
                        _, rh = bone_handle(w, n["name"])
                        rot_hit = (math.hypot(wp[0] - rh[0],
                                              wp[1] - rh[1])
                                   <= 10.0 / view.zoom)
                    hit = (None if rot_hit
                           else _joint_hit(wp, w, nodes,
                                           14.0 / view.zoom, jit_w))
                    if rot_hit:
                        drag["mode"] = "rot"
                        drag["center"] = bone_origin(w, n["name"])
                        drag["last"] = wp
                    elif hit:
                        try:
                            sel = [n["name"] for n in nodes].index(hit)
                        except ValueError:
                            pass
                        n = sel_node()
                        if pivot_mode and n and "part" in n:
                            drag["mode"] = "pivot"
                        else:
                            drag["mode"] = "joint"
                        drag["last"] = wp
                    else:
                        drag["mode"] = "pan"
                        drag["last"] = e.pos
            elif e.type == pygame.MOUSEMOTION and drag["mode"]:
                if drag["mode"] == "pan":
                    view.pan[0] += e.pos[0] - drag["last"][0]
                    view.pan[1] += e.pos[1] - drag["last"][1]
                    drag["last"] = e.pos
                elif drag["mode"] == "rot":
                    n = sel_node()
                    if n:
                        wp = s2w(e.pos)
                        w = world_mats()
                        if n["name"] in w:
                            cx, cy = bone_origin(w, n["name"])
                            ang = math.degrees(math.atan2(
                                wp[1] - cy, wp[0] - cx))
                            par = n.get("parent")
                            pa = w[par]["angle"] if par in w else 0.0
                            pose_a = rig.pose(n["name"], 0.0).get(
                                "angle", 0.0)
                            n["a0"] = round(
                                (ang - pa - pose_a + 180.0) % 360.0
                                - 180.0, 1)
                            rebuild_skeleton()
                elif drag["mode"] == "joint":
                    n = sel_node()
                    if n:
                        wp = s2w(e.pos)
                        linv = mat_lin_inv(parent_world_mat(n))
                        dx, dy = lin_apply(
                            linv, wp[0] - drag["last"][0],
                            wp[1] - drag["last"][1])
                        n["x"] = round(float(n.get("x", 0.0)) + dx, 2)
                        n["y"] = round(float(n.get("y", 0.0)) + dy, 2)
                        drag["last"] = wp
                        rebuild_skeleton()
                elif drag["mode"] == "pivot":
                    n = sel_node()
                    if n and "part" in n:
                        wp = s2w(e.pos)
                        w = world_mats()
                        if n["name"] in w:
                            dwx = wp[0] - drag["last"][0]
                            dwy = wp[1] - drag["last"][1]
                            drag["last"] = wp
                            # move the sprite with the cursor: the joint
                            # stays put, the pivot shifts opposite the drag
                            cl = lin_apply(
                                mat_lin_inv(w[n["name"]]["M"]), dwx, dwy)
                            jinv = mat_lin_inv(part_src_to_local(n["part"]))
                            sdx, sdy = lin_apply(jinv, cl[0], cl[1])
                            p = n["part"]
                            pv = list(p.get("pivot") or [0.0, 0.0])
                            pv[0] = round(pv[0] - sdx, 1)
                            pv[1] = round(pv[1] - sdy, 1)
                            p["pivot"] = pv
                            rebuild_skeleton()
                            rebuild_one_part(n["name"])
            elif e.type == pygame.MOUSEBUTTONUP:
                drag["mode"] = None

        # ---- draw ----
        screen.fill((110, 110, 110))
        z = view.zoom
        surf = render_frame(0.0, rig, "X", mouths, parts, scale=z)
        old_clip = screen.get_clip()
        screen.set_clip((0, 0, CANVAS_W, CANVAS_H))
        screen.blit(surf, (round(view.pan[0]), round(view.pan[1])))

        world = rig.compute_world(0.0)
        sel_name = (sel_node() or {}).get("name")

        def S(p):
            q = w2s(p)
            return (round(q[0]), round(q[1]))

        jpos = {}
        for n in nodes:
            name = n.get("name")
            if name in world:
                jpos[name] = S(bone_origin(world, name))
        jit = coincident_jitter(list(jpos.items()), 22.0)

        def JP(name):
            p = jpos[name]
            ox, oy = jit.get(name, (0.0, 0.0))
            return (round(p[0] + ox), round(p[1] + oy))

        # bone links at the true pivot positions
        for n in nodes:
            name = n.get("name")
            if name in world and name in jpos:
                par = n.get("parent")
                if par in jpos:
                    pygame.draw.line(screen, (255, 224, 64),
                                     jpos[par], jpos[name], 3)
        # phantom markers show where the links actually meet
        for p in jpos.values():
            pygame.draw.circle(screen, (130, 130, 130), p, 4, 1)

        for n in nodes:
            name = n.get("name")
            if name not in world:
                continue
            jp = JP(name)
            is_sel = name == sel_name
            if is_sel and pivot_mode:
                col = (255, 210, 80)
            elif is_sel:
                col = (255, 255, 255)
            else:
                col = (255, 105, 255)
            pygame.draw.circle(screen, col, jp,
                               10 if is_sel else 7, 4 if is_sel else 3)
        if sel_name and sel_name in world and not pivot_mode:
            joint, rh = bone_handle(world, sel_name)
            pygame.draw.line(screen, (255, 0, 80), JP(sel_name),
                             S(rh), 4)
            pygame.draw.circle(screen, (255, 0, 80), S(rh), 6, 4)
        screen.set_clip(old_clip)

        draw_panel()
        if prompt is not None:
            txt = ("save rig? [Y]es [N]o [ESC]cancel" if prompt == "save"
                   else f"{prompt[1]}? [Y]es [N]o [ESC]cancel")
            tw = small.size(txt)[0]
            pygame.draw.rect(screen, (20, 20, 20),
                             (CANVAS_W // 2 - tw // 2 - 14,
                              CANVAS_H // 2 - 26, tw + 28, 52),
                             border_radius=6)
            screen.blit(small.render(txt, True, (230, 230, 230)),
                        (CANVAS_W // 2 - tw // 2, CANVAS_H // 2 - 8))
        status = (f"pivot={'ON - drag moves sprite' if pivot_mode else 'off'}  "
                  "joint:select/move  rot-handle:rotate  empty:pan  "
                  "wheel:zoom  shift=small steps")
        screen.blit(small.render(status, True, (50, 50, 50)),
                    (6, CANVAS_H + 30))
        pygame.display.flip()

    return "back"


def _joint_hit(wp, world, nodes, tol, jit=None):
    """Nearest joint handle within tol world units, or None.
    jit maps name -> world-unit offset matching the drawn handle."""
    jit = jit or {}
    best, best_d = None, tol
    for n in nodes:
        name = n.get("name")
        if name not in world:
            continue
        x, y = bone_origin(world, name)
        ox, oy = jit.get(name, (0.0, 0.0))
        d = math.hypot(wp[0] - x - ox, wp[1] - y - oy)
        if d < best_d:
            best, best_d = name, d
    return best


__all__ = ["run_rig_editor"]
