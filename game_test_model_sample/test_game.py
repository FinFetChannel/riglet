"""test_game.py -- interactive demo for the cutout player.

Run from a project folder: every *.json rig file becomes a switchable clip.

For web with pygbag, name this file main.py and put cutout_player.py beside it,
run "pygbag . " inside the folder to build the web version.
"""

import glob
import os
import sys
import asyncio

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pygame

try:
    from cutout_player import CutoutModel, Animator
except:
    print("You should copy cutout_player.py to the game folder for portability")
    from riglet.cutout_player import CutoutModel, Animator

CONFIG = "model/config.json"
SCREEN = (800, 800)

async def main():
    pygame.init()
    screen = pygame.display.set_mode(SCREEN)
    pygame.display.set_caption("cutout test")
    clock = pygame.time.Clock()
    font = pygame.font.SysFont("consolas", 16)

    model = CutoutModel(CONFIG, scale=1, cache_frames=1, supersample=1)
    #model.set_view(250, 100, 325, 670)   # x, y, w, h in source px
    
    clip_i = 0
    clip_paths = sorted(glob.glob("output/*.json"))
    clips = [model.clip(p, name=os.path.splitext(os.path.basename(p))[0])
             for p in clip_paths]
    anim = Animator(model, clips[clip_i])

    display_scale = 1.0
    loop_on = True
    auto_lipsync = True
    music_started = False
    if not pygame.mixer.get_init():
        try:
            pygame.mixer.init()
        except pygame.error:
            pass

    mouths = sorted(model.mouths.keys())
    mouth_i = 0

    def clip_cues(clip):
        return getattr(clip, "shape_at", None)

    def start_clip():
        """Switch to clips[clip_i]: loop mode, mouth state, audio."""
        nonlocal mouth_i, music_started
        anim.play_clip(clips[clip_i])
        anim.loop = loop_on
        mouth_i = 0
        if auto_lipsync and clip_cues(anim.clip):
            anim.set_mouth(anim.clip.shape_at(anim.t))
        else:
            anim.set_mouth(mouths[mouth_i] if mouths else None)
        pygame.mixer.music.stop()
        music_started = False
        if auto_lipsync and getattr(anim.clip, "audio", None):
            try:
                pygame.mixer.music.load(anim.clip.audio)
                pygame.mixer.music.play(-1 if loop_on else 0)
                music_started = True
            except pygame.error:
                pass

    start_clip()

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
                    start_clip()
                elif e.key == pygame.K_q:
                    auto_lipsync = False
                    if mouths:
                        mouth_i = (mouth_i + 1) % len(mouths)
                        anim.set_mouth(mouths[mouth_i])
                elif e.key == pygame.K_a:
                    auto_lipsync = not auto_lipsync
                    if auto_lipsync and clip_cues(anim.clip):
                        anim.set_mouth(anim.clip.shape_at(anim.t))
                    elif mouths:
                        anim.set_mouth(mouths[mouth_i])
                    else:
                        print("no lip-sync cues for this clip")
                elif e.key == pygame.K_l:
                    loop_on = not loop_on
                    anim.loop = loop_on
                    if not anim.playing:
                        anim.play_clip(anim.clip)
                        anim.loop = loop_on

        # hold W/E to zoom smoothly
        keys = pygame.key.get_pressed()
        if keys[pygame.K_w]:
            display_scale = min(4.0, display_scale + dt * 1.5)
        if keys[pygame.K_e]:
            display_scale = max(0.1, display_scale - dt * 1.5)

        anim.update(dt)

        if auto_lipsync and clip_cues(anim.clip):
            anim.set_mouth(anim.clip.shape_at(anim.t))
        if not loop_on and not anim.playing and music_started:
            pygame.mixer.music.stop()
            music_started = False

        surf = anim.surface()
        if display_scale != 1.0:
            w, h = surf.get_size()
            surf = pygame.transform.smoothscale(
                surf, (max(1, int(w * display_scale)),
                       max(1, int(h * display_scale))))
        rect = surf.get_rect(center=(SCREEN[0] // 2, 200 + display_scale*200))

        screen.fill((40, 44, 52))
        pygame.draw.rect(screen, (255,255,0), rect, )
        screen.blit(surf, rect)

        lipsync = ("auto" if auto_lipsync and clip_cues(anim.clip)
                   else "manual")
        hud = (f"{anim.clip.name}   mouth: {anim.mouth_shape}   "
               f"lipsync:{lipsync} loop:{'on' if loop_on else 'off'}   "
               f"scale: {display_scale:.2f}   \n"
               f"[SPACE] clip  [Q/A] mouth  [L] loop  "
               f"[W/E] scale FPS:{int(fps)}")

        screen.blit(font.render(hud, True, (100, 100, 110)), (10, 10))
        pygame.display.flip()
        await asyncio.sleep(0)

    pygame.quit()


if __name__ == "__main__":
    asyncio.run(main())
