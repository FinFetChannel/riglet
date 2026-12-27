"""Project picker and asset setup — the app's startup screen.

Projects are plain folders containing ``project.json`` (optional), ``rig.json``,
and asset references. The registry at ``paths.PROJECTS_FILE`` remembers which
folders the user has opened before. Assets may live inside the project folder
or at absolute external paths; "bundle assets" copies them inside.
"""

import json
import os
import shutil
import time

from .paths import APP_ROOT, PROJECTS_FILE, read_json
from .settings import get_setting, set_setting
from .tools import tool_status

# external tools configurable in the config screen
TOOLS = (("rhubarb", "rhubarb lip-sync tool"),
         ("ffmpeg", "ffmpeg — video export"),
         ("ffprobe", "ffprobe — audio info"))


MAX_PROJECTS = 5


def _project_ts(p):
    """Last-opened timestamp, falling back to folder mtime."""
    ts = p.get("ts")
    if ts:
        return ts
    try:
        return os.path.getmtime(p["path"])
    except OSError:
        return 0


def load_registry():
    data = read_json(PROJECTS_FILE, {})
    projs = data.get("projects", []) if isinstance(data, dict) else []
    projs = [p for p in projs
             if isinstance(p, dict) and p.get("path")
             and os.path.isdir(p["path"])]
    if len(projs) > MAX_PROJECTS:
        projs = sorted(projs, key=_project_ts, reverse=True)[:MAX_PROJECTS]
        save_registry(projs)
    return projs


def save_registry(projects):
    with open(PROJECTS_FILE, "w") as f:
        json.dump({"projects": projects}, f, indent=2)


def project_name(path):
    meta = read_json(os.path.join(path, "project.json"), {})
    return (meta.get("name") if isinstance(meta, dict) else None) \
        or os.path.basename(os.path.normpath(path))


def register_project(path):
    path = os.path.abspath(path)
    projs = load_registry()
    for p in projs:
        if os.path.abspath(p["path"]) == path:
            p["name"] = project_name(path)
            p["ts"] = time.time()
            save_registry(projs)
            return p
    entry = {"name": project_name(path), "path": path,
             "ts": time.time()}
    projs.append(entry)
    while len(projs) > MAX_PROJECTS:
        projs.remove(min(projs, key=_project_ts))
    projs.sort(key=lambda p: p.get("name", "").lower())
    save_registry(projs)
    return entry


def touch_project(path):
    """Refresh a registered project's last-opened time."""
    ap = os.path.abspath(path)
    projs = load_registry()
    for p in projs:
        if os.path.abspath(p["path"]) == ap:
            p["ts"] = time.time()
            save_registry(projs)
            return


# ---------------- asset resolution / bundling ----------------

def _resolve_in_project(proj_dir, value, default):
    """Mirror paths._resolve_asset for an arbitrary project dir."""
    if not value:
        value = default
    if os.path.isabs(value):
        return value
    return os.path.join(proj_dir, value)


def _store_asset(proj_dir, path, default_name):
    """Value to write into project.json: relative if inside proj, else abs."""
    if not path:
        return ""
    ap = os.path.abspath(path)
    try:
        rel = os.path.relpath(ap, proj_dir)
        if not rel.startswith(".."):
            return rel
    except ValueError:
        pass
    return ap


def read_project_assets(proj_dir):
    """Return resolved (model_dir, audio_path) for a project."""
    meta = read_json(os.path.join(proj_dir, "project.json"), {})
    assets = meta.get("assets", {}) if isinstance(meta, dict) else {}
    model = _resolve_in_project(proj_dir, assets.get("model"), "model")
    audio = _resolve_in_project(proj_dir, assets.get("audio"),
                                "voice.ogg")
    return model, audio


def bundle_assets(proj_dir):
    """Copy external assets into the project folder; rewrite project.json."""
    proj_dir = os.path.abspath(proj_dir)
    meta_path = os.path.join(proj_dir, "project.json")
    meta = read_json(meta_path, {})
    if not isinstance(meta, dict):
        meta = {}
    assets = dict(meta.get("assets", {}))
    model, audio = read_project_assets(proj_dir)

    def bundle_dir(cur, key, default):
        target = os.path.join(proj_dir, default)
        if not cur or not os.path.isdir(cur):
            return
        if os.path.abspath(cur) == os.path.abspath(target):
            assets[key] = default
            return
        if os.path.exists(target):
            shutil.rmtree(target)
        shutil.copytree(cur, target)
        assets[key] = default

    bundle_dir(model, "model", "model")
    if audio and os.path.isfile(audio):
        ap = os.path.abspath(audio)
        target = os.path.join(proj_dir, os.path.basename(ap))
        if os.path.abspath(ap) != os.path.abspath(target):
            shutil.copy2(ap, target)
        assets["audio"] = os.path.basename(ap)
    meta["assets"] = assets
    meta.setdefault("name", project_name(proj_dir))
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=2)


def project_asset_values(proj_dir):
    """Stored asset paths resolved to absolute, None where unset."""
    meta = read_json(os.path.join(proj_dir, "project.json"), {})
    pa = meta.get("assets", {}) if isinstance(meta, dict) else {}
    if not isinstance(pa, dict):
        pa = {}
    out = {}
    for key, default in (("model", "model"), ("audio", "voice.ogg")):
        v = pa.get(key)
        out[key] = _resolve_in_project(proj_dir, v, default) if v else None
    return out


def update_project_assets(proj_dir, model=None, audio=None, bundle=False):
    """Rewrite a project's asset entries in project.json."""
    proj_dir = os.path.abspath(proj_dir)
    meta_path = os.path.join(proj_dir, "project.json")
    meta = read_json(meta_path, {})
    if not isinstance(meta, dict):
        meta = {}
    meta["assets"] = {
        "model": _store_asset(proj_dir, model, "model"),
        "audio": _store_asset(proj_dir, audio, "voice.ogg"),
    }
    meta.setdefault("name", project_name(proj_dir))
    with open(meta_path, "w") as f:
        json.dump(meta, f, indent=2)
    if bundle:
        bundle_assets(proj_dir)


def create_project(proj_dir, model=None, audio=None, bundle=False):
    """Create a project folder + project.json; returns the folder path."""
    proj_dir = os.path.abspath(proj_dir)
    os.makedirs(proj_dir, exist_ok=True)
    assets = {
        "model": _store_asset(proj_dir, model, "model"),
        "audio": _store_asset(proj_dir, audio, "voice.ogg"),
    }
    meta = {"name": os.path.basename(proj_dir), "assets": assets}
    with open(os.path.join(proj_dir, "project.json"), "w") as f:
        json.dump(meta, f, indent=2)
    if bundle:
        bundle_assets(proj_dir)
    return proj_dir


# ---------------- asset helpers ----------------

def _has_pngs(d, depth=0):
    try:
        for f in os.listdir(d):
            p = os.path.join(d, f)
            if os.path.isfile(p) and f.endswith(".png"):
                return True
            if depth < 2 and os.path.isdir(p) and _has_pngs(p, depth + 1):
                return True
    except OSError:
        pass
    return False


def _fix_asset_dir(key, d):
    """Sanity-check a picked asset dir; returns the dir to actually use.

    If the folder has no PNGs but contains a 'model' subfolder that does
    (e.g. the app root was picked instead of <project>/model), descend into it.
    """
    if _has_pngs(d):
        return d
    sub = os.path.join(d, "model")
    if key == "model" and os.path.isdir(sub) and _has_pngs(sub):
        return sub
    return d


# ---------------- pygame UI ----------------

AUDIO_EXTS = (".wav", ".mp3", ".ogg", ".flac", ".aif", ".aiff")


def run_launcher():
    """Project picker. Returns a project dir path, or None to quit."""
    import pygame

    W, H = 800, 640
    ROW_H = 30
    if not pygame.get_init():
        pygame.init()
    screen = pygame.display.set_mode((W, H))
    app_name = "riglet"
    pygame.display.set_caption(f"{app_name} — projects")
    clock = pygame.time.Clock()
    font = pygame.font.SysFont("monospace", 16)
    small = pygame.font.SysFont("monospace", 12)

    projs = load_registry()
    sel = 0
    pick = None
    mode = "list"          # list | newpath | assets | browse
    text = ""
    new_dir = ""
    edit_proj = None      # set when configuring an existing project
    assets = {"model": None, "audio": None}
    bundle = False
    status = ""
    browse = {"dir": os.path.expanduser("~"), "kind": "dir",
              "key": None, "ret": None, "sel": 0, "top": 0,
              "entries": []}
    pending = {}          # staged config edits, applied on "ok"
    _tool_cache = {}      # (name, path) -> tool_status, avoids respawning

    def draw_text(s, pos, f=small, color=(220, 220, 220)):
        surf = f.render(s, True, color)
        screen.blit(surf, pos)

    def refresh_browse():
        """Rebuild the browse entry list for the current directory."""
        try:
            names = sorted(os.listdir(browse["dir"]))
        except OSError:
            names = []
        dirs, files = [], []
        for n in names:
            p = os.path.join(browse["dir"], n)
            if os.path.isdir(p):
                dirs.append(n)
            elif browse["kind"] == "audio" and \
                    n.lower().endswith(AUDIO_EXTS):
                files.append(n)
            elif browse["kind"] == "file":
                files.append(n)
        ent = []
        parent = os.path.dirname(os.path.abspath(browse["dir"]))
        if parent != os.path.abspath(browse["dir"]):
            ent.append(("..", "up", None))
        ent += [(n, "dir", n) for n in dirs]
        if browse["kind"] in ("audio", "file"):
            ent += [(n, "file", n) for n in files]
        if browse["kind"] == "dir":
            ent.append(("[select this folder]", "select", None))
        if browse["kind"] != "dir" or browse.get("none_label"):
            ent.append((browse.get("none_label") or "[none — silent]",
                        "none", None))
        browse["entries"] = ent
        browse["sel"] = min(browse["sel"], max(0, len(ent) - 1))
        browse["top"] = 0

    BROWSE_TOP = 90
    BROWSE_BOTTOM = H - 60

    def browse_visible():
        return max(1, (BROWSE_BOTTOM - BROWSE_TOP) // ROW_H)

    def browse_scroll():
        """Keep the selection inside the visible window."""
        vis = browse_visible()
        n = len(browse["entries"])
        if browse["sel"] < browse["top"]:
            browse["top"] = browse["sel"]
        elif browse["sel"] >= browse["top"] + vis:
            browse["top"] = browse["sel"] - vis + 1
        browse["top"] = max(0, min(browse["top"], max(0, n - vis)))

    def start_asset_setup(proj_dir):
        """Open the assets screen for an existing project, pre-filled."""
        nonlocal edit_proj, new_dir, assets, bundle
        edit_proj = os.path.abspath(proj_dir)
        new_dir = edit_proj
        assets.update(project_asset_values(edit_proj))
        bundle = False
        return "assets"

    def assets_all_local():
        """True when every picked asset already lives inside the project."""
        root = edit_proj or new_dir
        if not root:
            return False
        root = os.path.abspath(root)
        for v in assets.values():
            if not v:
                continue
            try:
                if os.path.commonpath([os.path.abspath(v), root]) != root:
                    return False
            except ValueError:
                return False
        return True

    def start_browse(kind, key=None, ret=None, initial=None,
                     none_label=None, back=None):
        browse.update({"kind": kind, "key": key, "ret": ret,
                       "dir": initial or os.path.expanduser("~"),
                       "sel": 0, "back": back,
                       "none_label": none_label})
        if not os.path.isdir(browse["dir"]):
            browse["dir"] = os.path.expanduser("~")
        refresh_browse()
        return "browse"

    PROJ_ROW_H = 56

    def project_row(y, label, sub, active, act):
        rect = pygame.Rect(40, y, W - 80, PROJ_ROW_H - 4)
        pygame.draw.rect(screen, (60, 70, 90) if active else (45, 48, 55),
                         rect, border_radius=4)
        pygame.draw.rect(screen, (90, 100, 115), rect, 1, border_radius=4)
        draw_text(label, (rect.x + 10, rect.y + 5), font)
        if sub:
            disp = sub if len(sub) < 95 else "…" + sub[-92:]
            draw_text(disp, (rect.x + 10, rect.y + 30), small,
                      (140, 140, 140))
        return rect, act

    def tool_effective(name):
        """(path, source, status) for display, honoring pending edits."""
        if name in pending:
            v = pending[name]
            if v:
                return v, "custom (unsaved)", _tstatus(name, v)
            auto = shutil.which(name)
            return auto, "auto (unsaved)", _tstatus(name, auto)
        custom = get_setting(name)
        if custom:
            return custom, "custom", _tstatus(name, custom)
        auto = shutil.which(name)
        return auto, ("auto" if auto else "not set"), _tstatus(name, auto)

    def _tstatus(name, path):
        key = (name, path)
        if key not in _tool_cache:
            _tool_cache[key] = tool_status(name, path)
        return _tool_cache[key]

    def pick_tool_browse(name):
        """Open the file browser to (re)point an external tool."""
        cur = tool_effective(name)[0]
        return start_browse(
            "file", key=name, ret="setting",
            initial=(os.path.dirname(cur)
                     if cur and os.path.exists(cur) else None),
            none_label="[auto — system PATH]", back="config")

    def browse_activate():
        """Handle Enter/click on the highlighted browse entry.

        Returns the mode to switch to ("browse" stays, otherwise leaves).
        """
        nonlocal status
        if not browse["entries"]:
            return "browse"
        i = min(browse["sel"], len(browse["entries"]) - 1)
        label, kind, payload = browse["entries"][i]
        if kind == "up":
            browse["dir"] = os.path.dirname(os.path.abspath(browse["dir"]))
            refresh_browse()
            return "browse"
        if kind == "dir":
            browse["dir"] = os.path.join(browse["dir"], payload)
            refresh_browse()
            return "browse"
        # terminal entries: file / select / none
        path = None
        if kind == "file":
            path = os.path.join(browse["dir"], payload)
        elif kind == "select":
            path = os.path.abspath(browse["dir"])
        if browse["ret"] == "open":
            if path:
                register_project(path)
                projs[:] = load_registry()
                status = f"added {path}"
                return start_asset_setup(path)
            return "list"
        if browse["ret"] == "setting":
            pending[browse["key"]] = path
            return "config"
        if browse["key"] is not None:
            if path and browse["kind"] == "dir":
                path = _fix_asset_dir(browse["key"], path)
            assets[browse["key"]] = path
        return "assets"

    running = True
    buttons = []
    last_click = {"t": 0, "idx": -1}
    while running:
        clock.tick(30)
        screen.fill((30, 32, 38))
        buttons = []
        if mode == "list":
            draw_text(f"{app_name} — projects", (40, 18), font,
                      (240, 240, 240))
            bad = [n for n, _ in TOOLS if tool_effective(n)[2] != "ok"]
            if bad:
                draw_text("warning: " + ", ".join(bad) +
                          " not ready — see config [C]",
                          (40, 50), small, (230, 150, 90))

        if mode == "list":
            y = 70
            for i, p in enumerate(projs):
                rect, act = project_row(
                    y, p.get("name", "?"), p.get("path", ""), i == sel,
                    ("select", i))
                buttons.append((rect, act))
                y += PROJ_ROW_H
            if not projs:
                draw_text("(no projects yet — press N for new)",
                          (60, y + 8), small, (130, 130, 130))
                y += ROW_H
            # action rows: (label, act, fill, edge)
            GREY = (45, 48, 55)
            EDGE = (90, 100, 115)
            acts = [
                ("edit project [ENTER]", ("open_sel",),
                 (52, 96, 58), (110, 190, 110)),
                ("new project [N]", ("mode_new",), GREY, EDGE),
                ("open project folder… [O]", ("mode_open",), GREY, EDGE),
                ("config [C]", ("mode_config",), GREY, EDGE),
                ("cancel [ESC/Q]", ("quit",), GREY, EDGE)]
            for label, act, fill, edge in acts:
                rect = pygame.Rect(40, y + 16, W - 80, ROW_H - 4)
                pygame.draw.rect(screen, fill, rect, border_radius=4)
                pygame.draw.rect(screen, edge, rect, 1, border_radius=4)
                draw_text(label, (rect.x + 10, rect.centery - 8), small)
                buttons.append((rect, act))
                y += ROW_H
            draw_text(status, (40, H - 30), small, (150, 150, 150))

        elif mode == "newpath":
            draw_text("new project folder:", (60, 120), font)
            draw_text(text + "_", (60, 160), font, (255, 220, 120))
            draw_text("[ENTER] create · [ESC] cancel", (60, 200), small,
                      (150, 150, 150))

        elif mode == "assets":
            if edit_proj:
                draw_text("project assets", (40, 16), font)
                pname = project_name(edit_proj)
                disp_dir = edit_proj if len(edit_proj) < 95 \
                    else "…" + edit_proj[-92:]
            else:
                draw_text("new project — assets", (40, 16), font)
                pname = ""
                disp_dir = new_dir if len(new_dir) < 95 \
                    else "…" + new_dir[-92:]
            if pname:
                draw_text(f"({pname})", (40, 34), small,
                          (140, 140, 140))
            draw_text(disp_dir, (40, 52 if pname else 40), small,
                      (140, 140, 140))
            draw_text("(empty = not set — no bundled defaults)",
                      (40, 70 if pname else 58), small, (140, 140, 140))
            y = 104 if pname else 92
            labels = {"model": "model folder (PNGs + config + mouths/)",
                      "audio": "audio file (optional)"}
            AROW_H = 42
            for key in ("model", "audio"):
                val = assets[key] or "(not set)"
                rect = pygame.Rect(40, y, W - 80, AROW_H - 4)
                pygame.draw.rect(screen, (45, 48, 55), rect,
                                 border_radius=4)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=4)
                draw_text(labels[key], (rect.x + 10, rect.y + 4), small,
                          (200, 200, 200))
                disp = val if len(val) < 80 else "…" + val[-77:]
                draw_text(disp, (rect.x + 10, rect.y + 22), small,
                          (120, 200, 140))
                buttons.append((rect, ("pick_asset", key)))
                y += AROW_H
            # bundle checkbox — only when some asset lives outside
            show_bundle = not assets_all_local()
            if not show_bundle:
                bundle = False
            if show_bundle:
                chk = pygame.Rect(40, y + 6, W - 80, ROW_H - 4)
                on = bundle
                pygame.draw.rect(screen,
                                 (50, 90, 60) if on else (45, 48, 55), chk,
                                 border_radius=4)
                pygame.draw.rect(screen,
                                 (120, 200, 120) if on else (90, 100, 115),
                                 chk, 1, border_radius=4)
                draw_text(("[x] " if on else "[ ] ") +
                          "copy assets into the project folder [B]",
                          (chk.x + 10, chk.centery - 8), small)
                buttons.append((chk, ("toggle_bundle",)))
                y += ROW_H + 8
            confirm_label = "open project [ENTER]" if edit_proj \
                else "create project [ENTER]"
            for label, act in ((confirm_label, ("confirm",)),
                               ("back [ESC]", ("mode_list",))):
                rect = pygame.Rect(40, y + 10, W - 80, ROW_H - 4)
                pygame.draw.rect(screen, (45, 48, 55), rect,
                                 border_radius=4)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=4)
                draw_text(label, (rect.x + 10, rect.centery - 8), small)
                buttons.append((rect, act))
                y += ROW_H

        elif mode == "config":
            draw_text("general config", (40, 16), font)
            ty = 80
            for i, (name, label) in enumerate(TOOLS):
                eff, tag, valid = tool_effective(name)
                rect = pygame.Rect(40, ty, W - 80, ROW_H + 10)
                pygame.draw.rect(screen, (45, 48, 55), rect,
                                 border_radius=4)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=4)
                draw_text(f"{i + 1}. {label}", (rect.x + 10, rect.y + 6),
                          small, (200, 200, 200))
                vcol = {"ok": (120, 220, 120),
                        "invalid": (230, 110, 110),
                        "missing": (140, 140, 140)}.get(
                            valid, (140, 140, 140))
                draw_text(f"[{tag} · {valid}]",
                          (rect.right - 185, rect.y + 6), small, vcol)
                disp = eff or "(not found)"
                if len(disp) > 80:
                    disp = "…" + disp[-77:]
                draw_text(disp, (rect.x + 10, rect.y + 24), small,
                          (120, 200, 140))
                buttons.append((rect, ("pick_tool", name)))
                ty += ROW_H + 16
            draw_text("[1-3] or click a tool to change the path",
                      (40, ty + 10), small, (150, 150, 150))
            bw = (W - 80 - 20) // 2
            for i, (label, act) in enumerate(
                    (("ok [ENTER]", ("config_ok",)),
                     ("cancel [ESC]", ("config_cancel",)))):
                r = pygame.Rect(40 + i * (bw + 20), H - 64, bw, 30)
                pygame.draw.rect(screen, (45, 48, 55), r,
                                 border_radius=4)
                pygame.draw.rect(screen, (90, 100, 115), r, 1,
                                 border_radius=4)
                draw_text(label, (r.x + 10, r.centery - 8), small)
                buttons.append((r, act))

        elif mode == "browse":
            what = {"model": "model folder",
                    "audio": "audio file"}.get(browse["key"], "folder")
            if browse["ret"] == "open":
                what = "project folder"
            elif browse["ret"] == "setting":
                what = dict(TOOLS).get(browse["key"], "tool") + " path"
            draw_text(f"select {what}", (40, 14), font)
            bdir = browse["dir"] if len(browse["dir"]) < 95 \
                else "…" + browse["dir"][-92:]
            draw_text(bdir, (40, 42), small, (140, 140, 140))
            y = BROWSE_TOP
            ent = browse["entries"]
            vis = browse_visible()
            browse["top"] = max(0, min(browse["top"],
                                       max(0, len(ent) - vis)))
            lo = browse["top"]
            hi = min(lo + vis, len(ent))
            if lo > 0:
                draw_text("▲", (W - 60, 60), small, (140, 140, 140))
            if hi < len(ent):
                draw_text("▼", (W - 60, H - 48), small, (140, 140, 140))
            for i in range(lo, hi):
                label, kind, payload = ent[i]
                active = i == browse["sel"]
                rect = pygame.Rect(60, y, W - 120, ROW_H - 6)
                col = (60, 70, 90) if active else (45, 48, 55)
                pygame.draw.rect(screen, col, rect, border_radius=4)
                pygame.draw.rect(screen, (90, 100, 115), rect, 1,
                                 border_radius=4)
                prefix = {"dir": "[d] ", "file": "[f] ",
                          "up": "[..] ", "select": "", "none": ""}.get(
                              kind, "")
                color = (220, 220, 220) if kind in ("dir", "file") \
                    else (140, 140, 140)
                draw_text(prefix + label, (rect.x + 10,
                                           rect.centery - 8), small,
                          color)
                buttons.append((rect, ("browse_idx", i)))
                y += ROW_H
            draw_text("[UP/DOWN] move · [ENTER] select · "
                      "[BACKSPACE] up · [ESC] back",
                      (40, H - 30), small, (150, 150, 150))

        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN:
                if mode == "newpath":
                    if e.key == pygame.K_RETURN and text.strip():
                        new_dir = os.path.abspath(
                            os.path.expanduser(text.strip()))
                        assets = {"model": None, "audio": None}
                        bundle = False
                        edit_proj = None
                        mode = "assets"
                    elif e.key == pygame.K_ESCAPE:
                        mode = "list"
                    elif e.key == pygame.K_BACKSPACE:
                        text = text[:-1]
                    elif e.unicode and e.unicode.isprintable():
                        text += e.unicode
                elif mode == "assets":
                    if e.key == pygame.K_RETURN:
                        if edit_proj:
                            update_project_assets(edit_proj, bundle=bundle,
                                                  **assets)
                            running = False
                            pick = edit_proj
                        else:
                            create_project(new_dir, bundle=bundle, **assets)
                            register_project(new_dir)
                            pick = new_dir
                            running = False
                    elif e.key == pygame.K_b and not assets_all_local():
                        bundle = not bundle
                    elif e.key == pygame.K_ESCAPE:
                        mode = "list"
                elif mode == "browse":
                    n = len(browse["entries"])
                    if e.key == pygame.K_UP and n:
                        browse["sel"] = (browse["sel"] - 1) % n
                        browse_scroll()
                    elif e.key == pygame.K_DOWN and n:
                        browse["sel"] = (browse["sel"] + 1) % n
                        browse_scroll()
                    elif e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        mode = browse_activate()
                    elif e.key in (pygame.K_BACKSPACE,
                                   pygame.K_LEFT):
                        par = os.path.dirname(
                            os.path.abspath(browse["dir"]))
                        if par != os.path.abspath(browse["dir"]):
                            browse["dir"] = par
                            browse["sel"] = 0
                            refresh_browse()
                    elif e.key == pygame.K_ESCAPE:
                        mode = browse.get("back") or \
                            ("assets" if browse["key"] else "list")
                elif mode == "config":
                    if e.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        for k, v in pending.items():
                            set_setting(k, v)
                        pending.clear()
                        mode = "list"
                    elif e.key == pygame.K_ESCAPE:
                        pending.clear()
                        mode = "list"
                    elif pygame.K_1 <= e.key <= pygame.K_3:
                        mode = pick_tool_browse(
                            TOOLS[e.key - pygame.K_1][0])
                else:
                    if e.key == pygame.K_UP and projs:
                        sel = (sel - 1) % len(projs)
                    elif e.key == pygame.K_DOWN and projs:
                        sel = (sel + 1) % len(projs)
                    elif e.key == pygame.K_n:
                        text = os.path.join(
                            os.path.expanduser("~"), "riglet_projects",
                            "new_project")
                        edit_proj = None
                        mode = "newpath"
                    elif e.key == pygame.K_o:
                        mode = start_browse("dir", ret="open",
                                            initial=os.path.expanduser("~"))
                    elif e.key == pygame.K_c:
                        mode = "config"
                    elif e.key in (pygame.K_q, pygame.K_ESCAPE):
                        running = False
                    elif e.key == pygame.K_RETURN and projs:
                        mode = start_asset_setup(projs[sel]["path"])
            elif e.type == pygame.MOUSEWHEEL and mode == "browse":
                vis = browse_visible()
                n = len(browse["entries"])
                browse["top"] = max(
                    0, min(browse["top"] - e.y,
                           max(0, n - vis)))
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                for rect, act in buttons:
                    if not rect.collidepoint(e.pos):
                        continue
                    if act[0] != "select":
                        last_click["idx"] = -1
                    if act[0] == "select":
                        now = pygame.time.get_ticks()
                        dbl = (last_click["idx"] == act[1] and
                               now - last_click["t"] < 400)
                        last_click.update({"t": now, "idx": act[1]})
                        sel = act[1]
                        if dbl:
                            # double-click opens the project directly,
                            # skipping the asset setup screen
                            pick = projs[sel]["path"]
                            running = False
                    elif act[0] == "open_sel" and projs:
                        mode = start_asset_setup(projs[sel]["path"])
                    elif act[0] == "mode_new":
                        text = os.path.join(
                            os.path.expanduser("~"), "riglet_projects",
                            "new_project")
                        edit_proj = None
                        mode = "newpath"
                    elif act[0] == "mode_open":
                        mode = start_browse("dir", ret="open",
                                            initial=os.path.expanduser("~"))
                    elif act[0] == "mode_config":
                        mode = "config"
                    elif act[0] == "config_ok":
                        for k, v in pending.items():
                            set_setting(k, v)
                        pending.clear()
                        mode = "list"
                    elif act[0] == "config_cancel":
                        pending.clear()
                        mode = "list"
                    elif act[0] == "pick_tool":
                        mode = pick_tool_browse(act[1])
                    elif act[0] == "pick_asset":
                        key = act[1]
                        init = new_dir if os.path.isdir(new_dir) \
                            else os.path.expanduser("~")
                        if key == "audio":
                            mode = start_browse("audio", key=key,
                                                initial=init,
                                                none_label="[none — silent]")
                        else:
                            mode = start_browse(
                                "dir", key=key, initial=init,
                                none_label="[none — no model]")
                    elif act[0] == "toggle_bundle":
                        bundle = not bundle
                    elif act[0] == "browse_idx":
                        browse["sel"] = act[1]
                        browse_scroll()
                        mode = browse_activate()
                    elif act[0] == "confirm":
                        if edit_proj:
                            update_project_assets(edit_proj, bundle=bundle,
                                                  **assets)
                            running = False
                            pick = edit_proj
                        else:
                            create_project(new_dir, bundle=bundle, **assets)
                            register_project(new_dir)
                            pick = new_dir
                            running = False
                    elif act[0] == "mode_list":
                        mode = "list"
                    elif act[0] == "quit":
                        running = False
                    break

        pygame.display.flip()

    pygame.quit()
    return pick


__all__ = [
    "bundle_assets", "create_project", "load_registry",
    "project_asset_values", "project_name", "read_project_assets",
    "register_project", "run_launcher", "save_registry", "touch_project",
    "update_project_assets",
]
