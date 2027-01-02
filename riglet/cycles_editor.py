"""Cycle-slot manager: assign presets or custom loops to cycle slots.

Launched from the timeline editor's "cycles" button. Slots 0-8 map to the
timeline number keys 1-9; the rest are reachable through the insert-cycle
overlay. Slot entries live in
cycles.json; preset slots store only a name so presets.py edits regenerate
them, while custom slots store baked one-period keyframes editable through
the timeline editor's cycle mode.
"""

import importlib

from . import cycles as cycles_mod
from . import presets as presets_mod
from .paths import CANVAS_H

TL_H_HINT = 40


def run_cycles_editor(screen):
    import pygame

    clock = pygame.time.Clock()
    font = pygame.font.SysFont("monospace", 14)
    small = pygame.font.SysFont("monospace", 11)

    slots = cycles_mod.load_slots()
    sel = 0
    buttons = []
    running = True

    def presets():
        importlib.reload(presets_mod)
        return presets_mod.PRESETS

    def entry_label(i, plist):
        e = slots.get(i)
        if e is None:
            return "— empty —", (110, 110, 110)
        if "preset" in e:
            period = next((p for n, _, p in plist if n == e["preset"]), None)
            ptxt = f"{period:.2f}s" if period else "?"
            return f"{e['preset']}  preset  {ptxt}", (120, 170, 220)
        return (f"{e.get('name', 'custom')}  custom  "
                f"{float(e.get('period', 1.0)):.2f}s"), (220, 170, 120)

    def assign_preset(name):
        slots[sel] = {"preset": name}
        cycles_mod.save_slots(slots)

    def new_custom():
        slots[sel] = {"name": f"cycle{sel + 1}", "period": 1.0, "keys": {}}
        cycles_mod.save_slots(slots)
        edit_slot()

    def edit_slot():
        entry = slots.get(sel)
        if entry is None:
            return
        cyc = cycles_mod.entry_cycle(entry, presets())
        if cyc is None:
            return
        name, period, keys = cyc
        from .timeline_editor import run_editor
        res = run_editor({"name": name, "period": period, "keys": keys},
                         screen=screen)
        if res is not None and res[0] is not None:
            new_keys, new_period = res
            slots[sel] = {"name": name,
                          "period": new_period or period,
                          "keys": new_keys}
            cycles_mod.save_slots(slots)

    def clear_slot():
        slots.pop(sel, None)
        cycles_mod.save_slots(slots)

    def bump_period(f):
        e = slots.get(sel)
        if not e or "preset" in e:
            return
        e["period"] = round(min(max(float(e.get("period", 1.0)) * f,
                                    0.1), 10.0), 3)
        e["keys"] = cycles_mod.normalize_keys(e.get("keys", {}),
                                             e["period"])
        cycles_mod.save_slots(slots)

    while running:
        clock.tick(30)
        del buttons[:]
        plist = presets()
        screen.fill((30, 32, 38))
        screen.blit(font.render("cycles", True, (220, 220, 220)), (12, 10))
        screen.blit(small.render("assign presets/custom loops to cycle slots "
                                 "(1-9 = keys)", True, (130, 130, 130)),
                    (12, 30))

        # slot list (scrollable — more slots than fit on screen)
        vis = max(1, (CANVAS_H - 80) // 30)
        scroll = max(0, min(sel - vis + 1, cycles_mod.N_SLOTS - vis))
        scroll = min(scroll, sel)
        for i in range(scroll, min(cycles_mod.N_SLOTS, scroll + vis)):
            y = 56 + (i - scroll) * 30
            rect = pygame.Rect(12, y, 380, 26)
            if i == sel:
                pygame.draw.rect(screen, (60, 70, 90), rect, border_radius=4)
            pygame.draw.rect(screen, (90, 100, 115), rect, 1, border_radius=4)
            label, col = entry_label(i, plist)
            screen.blit(small.render(f"{i + 1}  {label}", True, col),
                        (rect.x + 8, rect.centery - 6))
            buttons.append((rect, ("slot", i)))
        if cycles_mod.N_SLOTS > vis:
            screen.blit(small.render(
                f"slots {scroll + 1}-{min(cycles_mod.N_SLOTS, scroll + vis)}"
                f" of {cycles_mod.N_SLOTS} — scroll with UP/DOWN",
                True, (110, 110, 110)), (12, 56 + vis * 30 + 2))

        # preset assignments
        x = 420
        screen.blit(small.render("assign preset:", True, (150, 150, 150)),
                    (x, 56))
        for i, (name, _, period) in enumerate(plist):
            y = 76 + i * 26
            rect = pygame.Rect(x, y, 200, 22)
            pygame.draw.rect(screen, (55, 65, 80), rect, border_radius=4)
            pygame.draw.rect(screen, (90, 100, 115), rect, 1, border_radius=4)
            screen.blit(small.render(f"{name}  ({period:.2f}s)", True,
                                     (225, 225, 225)),
                        (rect.x + 8, rect.centery - 6))
            buttons.append((rect, ("preset", name)))

        # actions for selected slot
        ay = 76 + len(presets()) * 26 + 16
        acts = [("new custom", "new"), ("edit", "edit"),
                ("period -", "pminus"), ("period +", "pplus"),
                ("clear slot", "clear"), ("back [ESC]", "back")]
        for j, (label, act) in enumerate(acts):
            col = j % 2
            row = j // 2
            rect = pygame.Rect(x + col * 210, ay + row * 30, 200, 24)
            color = ((115, 70, 70) if act == "clear"
                     else (45, 100, 215) if act == "back"
                     else (55, 105, 105) if act == "edit"
                     else (55, 65, 80))
            pygame.draw.rect(screen, color, rect, border_radius=4)
            pygame.draw.rect(screen, (90, 100, 115), rect, 1, border_radius=4)
            ts = small.render(label, True, (235, 235, 235))
            screen.blit(ts, (rect.centerx - ts.get_width() // 2,
                             rect.centery - ts.get_height() // 2))
            buttons.append((rect, ("act", act)))

        screen.blit(small.render(
            "click a preset to assign it to the selected slot · "
            "edit opens the loop in the timeline editor",
            True, (120, 120, 120)), (12, CANVAS_H + TL_H_HINT - 20))

        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    running = False
                elif e.key in (pygame.K_UP, pygame.K_DOWN):
                    sel = (sel + (-1 if e.key == pygame.K_UP else 1)
                           ) % cycles_mod.N_SLOTS
                elif e.key == pygame.K_RETURN:
                    edit_slot()
                elif e.key == pygame.K_DELETE:
                    clear_slot()
                elif pygame.K_1 <= e.key <= pygame.K_9:
                    sel = e.key - pygame.K_1
            elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                for rect, act in buttons:
                    if rect.collidepoint(e.pos):
                        if act[0] == "slot":
                            sel = act[1]
                        elif act[0] == "preset":
                            assign_preset(act[1])
                        elif act[0] == "act":
                            {"new": new_custom, "edit": edit_slot,
                             "pminus": lambda: bump_period(1 / 1.25),
                             "pplus": lambda: bump_period(1.25),
                             "clear": clear_slot,
                             "back": lambda: None}[act[1]]()
                            if act[1] == "back":
                                running = False
                        break
        pygame.display.flip()

    return "back"


__all__ = ["run_cycles_editor"]
