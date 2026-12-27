"""test_game.py -- interactive demo for the cutout player.

Run from a project folder: every *.json rig file becomes a switchable clip.
"""

import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

from riglet.cutout_player import CutoutModel, Animator

CONFIG = "model/config.json"
SCREEN = (1024, 800)


def find_clips():
    """Every *.json in the folder becomes a switchable clip."""
    paths = sorted(glob.glob("output/*.json"))
    if not paths and os.path.exists("rig.json"):
        paths = ["rig.json"]
    print(paths)
    return paths or ["rig1.json"]


def main():
    pygame.init()
    screen = pygame.display.set_mode(SCREEN)
    pygame.display.set_caption("cutout test")
    clock = pygame.time.Clock()
    font = pygame.font.SysFont("consolas", 16)

    model = CutoutModel(CONFIG, scale=1, cache_frames=1, supersample=1)
    model.set_view(250, 100, 325, 670)   # x, y, w, h in source px
    
    clip_i = 1
    clip_paths = find_clips()
    clips = [model.clip(p, name=os.path.splitext(os.path.basename(p))[0])
             for p in clip_paths]
    anim = Animator(model, clips[clip_i])
    
    display_scale = 1.0

    def mouths_for_current_clip():
        return sorted(model.mouths.keys())

    mouths = mouths_for_current_clip()
    mouth_i = 0
    anim.set_mouth(mouths[mouth_i] if mouths else None)

    running = True
    while running:
        dt = clock.tick() / 1000.0
        fps = clock.get_fps()

        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_SPACE:
                    clip_i = (clip_i + 1) % len(clips)
                    anim.play_clip(clips[clip_i])
                    mouths = mouths_for_current_clip()
                    mouth_i = 0
                    anim.set_mouth(mouths[mouth_i] if mouths else None)
                elif e.key == pygame.K_q:
                    if mouths:
                        mouth_i = (mouth_i + 1) % len(mouths)
                        anim.set_mouth(mouths[mouth_i])

        # hold W/E to zoom smoothly
        keys = pygame.key.get_pressed()
        if keys[pygame.K_w]:
            display_scale = min(4.0, display_scale + dt * 1.5)
        if keys[pygame.K_e]:
            display_scale = max(0.1, display_scale - dt * 1.5)

        anim.update(dt)

        surf = anim.surface()
        if display_scale != 1.0:
            w, h = surf.get_size()
            surf = pygame.transform.smoothscale(
                surf, (max(1, int(w * display_scale)),
                       max(1, int(h * display_scale))))
        rect = surf.get_rect(center=(SCREEN[0] // 2, SCREEN[1] // 2))

        screen.fill((40, 44, 52))
        pygame.draw.rect(screen, (255,255,0), rect, )
        screen.blit(surf, rect)

        hud = (f"{anim.clip.name}   mouth: {anim.mouth_shape}   "
               f"scale: {display_scale:.2f}   "
               f"[SPACE] clip  [Q] mouth  [W/E] scale FPS:{int(fps)}")

        screen.blit(font.render(hud, True, (200, 200, 210)), (10, 10))
        pygame.display.flip()

    pygame.quit()


if __name__ == "__main__":
    main()
