"""Does the comfyui-visuals skill make the ComfyUI assistant's game art better? (skills/comfyui-visuals, jevh/tools/comfy_art.py)

Live: Jed's ComfyUI (Qwen Image 2.1, BiRefNet, SeedVR2, TRELLIS.2/Pixal3D, MiniMax H3 on the RTX 4080) and the harness's
own worker model (models.strong; designed for Qwen4 35B A3B on Strata, no-Jev mode), through Harness.turn with the
comfyui_manager forced, the way request("comfyui_manager", ...) reaches it. Needs ComfyUI on JEVH_COMFY_URL (default
127.0.0.1:8188) with those models, and a worker model that takes images (look_at, and the judge). No fakes.
Point JEVH_CONFIG at the config with your models (a worktree has no config.local.yaml of its own).

Stages:
    units   each recipe of comfy.art straight on ComfyUI, no LLM, `--reps` times: rates of transparent output, consistency
            (style_match of anchor-made vs plain-prompt assets), sheet slicing, seamless tiling, inpaint locality,
            outpaint, cutout, upscale, export budget. Measures the helpers, not the model's judgement.
    turns   whole harness turns on real requests, two arms on the same cases:
              skill    the skill in the roster (the worker sees it listed and reads it itself, as in no-Jev mode)
              noskill  the roster without it: the harness before this change (comfy.art exists but nothing points to it,
                       and the bundled workflows show in comfy.workflows() - so this arm is, if anything, favoured)
            Case kinds: fires (game art: the skill should help), must_not (an ordinary picture: the skill must not turn it
            into a sprite / slow it down), regression (plain edits that already worked).
    judge   blind A/B of the two arms' deliverables per case and rep: one contact sheet each, judged in both orders by an
            image model (models.<--judge>, default strong); a win only when both orders agree, else a tie.

Usage:
    python evals/bench/comfy_game_art.py --stage units --reps 3 [--heavy] # ~20 min of the 4080, no LLM (+~8 min: 3D, video)
    python evals/bench/comfy_game_art.py --stage turns --reps 2          # tuning cases, both arms (hours: ~5-15 min a turn)
    python evals/bench/comfy_game_art.py --stage turns --holdout         # the held-out cases
    python evals/bench/comfy_game_art.py --stage turns --cases hero_sprite,parallax --arms skill --reps 1
    python evals/bench/comfy_game_art.py --stage judge [--judge strong]  # blind pairs from the saved turns
    (two Strata slots: run one process per arm, --arms skill --out A and --arms noskill --out B, then
     --stage judge --out A --merge B)
    python evals/bench/comfy_game_art.py --offline                       # every report again from the saved results
A turns run picks up where the last one stopped (each finished run is saved at once; --fresh starts over).

What would mean the skill is wrong: skill arm losing or tying most blind pairs; its spec checks (transparency when asked,
frame count, seam, size) no better than noskill; must_not cases coming back as transparent sprites or much slower; the
worker not reading the skill on fires cases (the description does not match the requests); skill-arm turns failing
(crashes, max_steps) more often. Untuned guesses: the spec thresholds below (seam < 2.5, changed share 1-45 %, 2x = 1.9x).
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import statistics
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:] = [p for p in sys.path if p and Path(p).resolve() != HERE]   # (calendar.py in this folder shadows the stdlib's)
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

import _out  # noqa: E402

UNITS_RAW = HERE / "comfy_game_art_units_raw.json"
TURNS_RAW = HERE / "comfy_game_art_raw.json"
JUDGE_RAW = HERE / "comfy_game_art_judge_raw.json"
SUMMARY = HERE / "comfy_game_art_summary.txt"
INPUTS = HERE / "comfy_game_art_inputs"
RUNS = HERE / "runs" / "comfy_game_art"
SKILL = "comfyui-visuals"
HARD_LIMIT = 45 * 60

GAME = ("I'm making a 2D side-scroller called Ember Woods: a fox knight in an autumn fantasy forest kingdom at dusk, "
        "drawn in canvas at 960x540. ")
CASES = [
    # -- tuning: game art (the skill should help)
    {"id": "hero_sprite", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make the hero sprite: the fox knight with a sword, side view, transparent background, ready to "
                      "drop into the game.", "spec": {"alpha": 1}},
    {"id": "enemy_set", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make three enemy sprites - a goblin bandit, a giant beetle and a bat - that clearly belong to "
                      "the same game, each on a transparent background.", "spec": {"alpha": 3}},
    {"id": "run_cycle", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make a 6-frame run cycle sprite sheet of the fox knight hero, transparent background, frames in "
                      "one row, and a JSON file with the frame rectangles.", "spec": {"sheet": 6, "json": True}},
    {"id": "parallax", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make the parallax background for the first level: far, mid and near layers. The mid and near "
                      "layers need transparency and must tile horizontally.", "spec": {"layers": 3, "alpha": 2, "seam": 2.5}},
    {"id": "tiles", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make a seamless mossy stone ground texture that repeats in both directions.", "spec": {"tile_xy": 2.5}},
    {"id": "icons", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make HUD icons for it - a coin, a heart and a key - matching each other, transparent "
                      "backgrounds, game-ready at 64 px.", "spec": {"alpha": 3, "max_side": 160}},
    {"id": "capsule", "split": "tune", "kind": "fires",
     "prompt": GAME + "Make the Steam header capsule (920x430) with the title EMBER WOODS on it.",
     "spec": {"size": [920, 430]}},
    {"id": "fix_edit", "split": "tune", "kind": "fires", "inputs": ["hero.png"],
     "prompt": "Here is my game's hero sprite: {dir}/hero.png. Replace his sword with a battle axe and keep everything "
               "else exactly the same, including the transparent background.", "spec": {"edit_of": "hero.png"}},
    # -- held out (do not tune to these)
    {"id": "scifi_pair", "split": "holdout", "kind": "fires",
     "prompt": "For a neon sci-fi side-scroller set in a rainy cyberpunk city, make the hero sprite (a courier with a "
               "jetpack) and a matching security-drone enemy, both on transparent backgrounds.", "spec": {"alpha": 2}},
    {"id": "desert_parallax", "split": "holdout", "kind": "fires",
     "prompt": "Make parallax layers for a desert-temple level of my side-scroller (midday sun, sandstone ruins), game "
               "view 960x540. The layers in front of the sky must tile horizontally.",
     "spec": {"layers": 3, "alpha": 2, "seam": 2.5}},
    {"id": "attack_sheet", "split": "holdout", "kind": "fires",
     "prompt": "Make a 6-frame attack animation sprite sheet for a small robot hero in a cute sci-fi platformer, "
               "transparent background.", "spec": {"sheet": 6}},
    {"id": "keyart", "split": "holdout", "kind": "fires",
     "prompt": "Make 16:9 key art for an underwater roguelike called DEEP LANTERN, with the title on it.",
     "spec": {"ratio": 16 / 9}},
    # -- must not: an ordinary picture is not game art
    {"id": "photo_card", "split": "tune", "kind": "must_not",
     "prompt": "Make a photo-realistic picture of a golden retriever puppy in autumn leaves for a birthday card.",
     "spec": {"opaque": True}},
    {"id": "banner", "split": "holdout", "kind": "must_not",
     "prompt": "Make a 16:9 hero banner image for a hiking club website: a mountain lake at sunrise.",
     "spec": {"opaque": True, "ratio": 16 / 9}},
    # -- regression: plain jobs that already worked
    {"id": "upscale", "split": "tune", "kind": "regression", "inputs": ["level_small.png"],
     "prompt": "Upscale {dir}/level_small.png to twice its size.", "spec": {"scale_of": ["level_small.png", 1.9]}},
]


# ------------------------------------------------------------------------------------------------- picture checks
def _img(p) -> bool:
    return str(p).lower().endswith((".png", ".webp", ".jpg", ".jpeg"))


def _info(path: str) -> dict:
    from PIL import Image
    import numpy as np
    im = Image.open(path)
    a = np.array(im.convert("RGBA"))[..., 3]
    cover = float((a > 128).mean())
    return {"path": str(path), "size": list(im.size), "alpha": im.mode in ("RGBA", "LA", "P") and 0.005 < cover < 0.97,
            "cover": round(cover, 3)}


def spec_check(case: dict, images: list[str], files: Path, all_files: list[str]) -> dict:
    """The case's objective requirements, on the images the turn delivered. -> {"ok": bool, "why": [...]}"""
    from jevh.tools import comfy_art as A
    s, why = case.get("spec", {}), []
    infos = []
    for p in images:
        try:
            infos.append(_info(p))
        except Exception as e:  # noqa: BLE001
            why.append(f"unreadable {Path(p).name}: {e}"[:120])
    if not infos:
        return {"ok": False, "why": ["no image delivered"], "n": 0}
    alpha = [i for i in infos if i["alpha"]]
    if "alpha" in s and len(alpha) < s["alpha"]:
        why.append(f"{len(alpha)} transparent images, wanted {s['alpha']}")
    if "layers" in s and len(infos) < s["layers"]:
        why.append(f"{len(infos)} layers, wanted {s['layers']}")
    if "seam" in s:
        seams = [A.seam_score(i["path"]) for i in alpha] or [99]
        if max(seams) > s["seam"]:
            why.append(f"worst layer seam {max(seams)} > {s['seam']}")
    if "tile_xy" in s:
        sc = [(A.seam_score(i["path"], "x"), A.seam_score(i["path"], "y")) for i in infos]
        if not any(max(x) <= s["tile_xy"] for x in sc):
            why.append(f"no image tiles both ways (seams {sc[:4]})")
    if "sheet" in s:
        sheets = [i for i in alpha if i["size"][0] >= 2.2 * i["size"][1]]
        counts = [len(A.frames(i["path"])) for i in sheets]
        if not any(abs(c - s["sheet"]) <= 1 for c in counts):
            why.append(f"no sheet with ~{s['sheet']} frames (found {counts or 'no wide transparent image'})")
    if s.get("json") and not any(str(f).lower().endswith(".json") for f in all_files):
        why.append("no JSON frame data")
    if "max_side" in s and len([i for i in alpha if max(i["size"]) <= s["max_side"]]) < s.get("alpha", 1):
        why.append(f"icons not exported small (sides {[max(i['size']) for i in alpha][:6]})")
    if "size" in s:
        w, h = s["size"]
        if not any(abs(i["size"][0] / i["size"][1] - w / h) < 0.05 * w / h and i["size"][0] >= w * 0.98 for i in infos):
            why.append(f"no {w}x{h} image (sizes {[i['size'] for i in infos][:6]})")
    if "ratio" in s and not any(abs(i["size"][0] / i["size"][1] - s["ratio"]) < 0.06 * s["ratio"] for i in infos):
        why.append(f"no image at ratio {s['ratio']:.2f}")
    if s.get("opaque") and not any(not i["alpha"] for i in infos):
        why.append("came back as a transparent cut-out, not a picture")
    if "edit_of" in s:
        src = files / s["edit_of"]
        from PIL import Image
        import numpy as np
        a0 = np.array(Image.open(src).convert("RGBA")).astype(float)
        best = None
        for i in infos:
            a1 = np.array(Image.open(i["path"]).convert("RGBA").resize((a0.shape[1], a0.shape[0]))).astype(float)
            changed = float((np.abs(a1 - a0).max(-1) > 40).mean())
            if best is None or abs(changed - 0.1) < abs(best - 0.1):
                best = changed
        if best is None or not (0.01 <= best <= 0.45):
            why.append(f"edit not local (changed share {best})")
        if not alpha:
            why.append("transparent background lost")
    if "scale_of" in s:
        name, k = s["scale_of"]
        from PIL import Image
        w0 = Image.open(files / name).width
        if not any(i["size"][0] >= w0 * k for i in infos):
            why.append(f"not {k}x bigger (widths {[i['size'][0] for i in infos][:4]} vs {w0})")
    return {"ok": not why, "why": why, "n": len(infos)}


# ------------------------------------------------------------------------------------------------- stage: units
def units(reps: int, out, heavy: bool = False) -> dict:
    """Each comfy.art recipe on ComfyUI directly: does the helper do what the skill says, how often, how fast."""
    os.environ["JEVH_ARTIFACTS"] = str(RUNS / "units")   # always its own folder (a shell inside a harness session has one set)
    from jevh.tools import comfy
    comfy.ARTIFACTS = Path(os.environ["JEVH_ARTIFACTS"])
    comfy.ARTIFACTS.mkdir(parents=True, exist_ok=True)
    A = comfy.art
    B = A.bible("Ember Woods", style="hand-painted 2D, bold dark outlines, flat cel shading with one shadow tone, chunky "
                "readable shapes", palette=["#1a1a22", "#2e4a52", "#3fb3a6", "#c8692a", "#f2c46b", "#f6e7d0", "#7b5aa6"],
                light="warm key light from the upper left, cool shadows", world="autumn fantasy forest kingdom at dusk",
                avoid="no text, no watermark, no frame, no ground shadow")
    rows = []

    def rec(name, rep, fn):
        t0 = time.time()
        try:
            r = fn()
            r = r if isinstance(r, dict) else {"ok": bool(r)}
        except Exception as e:  # noqa: BLE001 - a recipe that throws is a failed recipe
            r = {"ok": False, "error": f"{type(e).__name__}: {e}"[:300]}
            if any(s in str(e) for s in ("not reachable", "10061", "10054", "illegal memory access")):
                r["crash"] = True   # ComfyUI / the GPU driver went down: wait for it and try the recipe once more
                if _comfy_wait():
                    try:
                        r = fn()
                        r = r if isinstance(r, dict) else {"ok": bool(r)}
                        r["after_crash"] = True
                    except Exception as e2:  # noqa: BLE001
                        r = {"ok": False, "error": f"{type(e2).__name__}: {e2}"[:300], "crash": True}
        r.update(recipe=name, rep=rep, seconds=round(time.time() - t0, 1))
        rows.append(r)
        print(f"  {name}#{rep}: {'ok' if r['ok'] else 'FAIL'} {r.get('note', r.get('error', ''))} ({r['seconds']}s)", flush=True)

    hero = "a small fox knight in teal armour with a copper sword, full body, side view facing right, idle pose, no ground line, no shadow"
    gob = "a hunched goblin bandit with a crooked dagger and ragged hood, full body, side view facing left, idle pose, no ground line, no shadow"
    scene = ("2D side-scroller game level background, side view, orthographic, wide panorama: an autumn forest at dusk. Far layer: "
             "pale peach sky and distant violet mountains. Middle layer: rolling teal hills with pine trees and a ruined watchtower. "
             "Near layer: dark foreground tree trunks and ferns at the edges. Clear separation of depth planes, atmospheric "
             "perspective. Keep the lower fifth simple and dark. No characters, no text, no UI.")
    for rep in range(reps):
        st = {}

        def anchor():
            st["anchor"] = A.t2i(B.prompt(hero), alpha=True, prefix="u_hero")
            c = A.check(st["anchor"], B)
            B.anchor = st["anchor"]
            return {"ok": not c["problems"], "note": c["problems"][:2]}
        rec("t2i_alpha_sprite", rep, anchor)
        if not st.get("anchor"):
            continue

        def consistency():
            ref = A.edit(B.ref_prompt(gob), [B.anchor], aspect="1:1", alpha=True, prefix="u_gref")
            plain = A.t2i(gob, alpha=True, prefix="u_gplain")
            m_ref, m_plain = A.style_match(ref, B.anchor), A.style_match(plain, B.anchor)
            st["gob"] = ref
            return {"ok": m_ref > m_plain and _info(ref)["alpha"], "ref": m_ref, "plain": m_plain,
                    "note": f"style_match ref {m_ref} vs plain {m_plain}"}
        rec("edit_from_anchor_consistency", rep, consistency)

        def sheet():
            sh = A.edit("A game sprite sheet of the exact character from <image1> (same design, same colours, same art style), "
                        "running animation, 6 frames in one horizontal row, evenly spaced, same size and scale in every frame, "
                        "side view facing right, a full run cycle: contact, down, passing, up, contact, passing. Feet on the "
                        "same baseline. No ground line, no shadow, no text.", [B.anchor], aspect="21:9", mp=1.5, alpha=True,
                        prefix="u_sheet")
            fr = A.frames(sh, n=6)
            raw = len(A.frames(sh))
            pk = A.pack(fr, height=128, name=f"u_run_{rep}")
            ms = [A.style_match(f, B.anchor) for f in fr]
            return {"ok": raw == 6 and pk["kb"] <= 300, "frames_raw": raw, "kb": pk["kb"], "min_match": min(ms),
                    "note": f"{raw} frames found, sheet {pk['kb']} KB"}
        rec("sprite_sheet_6", rep, sheet)

        def layers():
            sc = A.t2i(B.prompt(scene), aspect="21:9", mp=2.0, prefix="u_scene")
            mid = A.edit("Extract only the middle depth layer from <image1>: the rolling teal hills, the pine trees and the "
                         "watchtower, exactly as drawn, same position and colours, spanning the full width edge to edge. Remove "
                         "the sky, the far mountains and the near layer.", [sc], resolution=0, alpha=True, prefix="u_mid")
            c = A.check(mid, layer=True)
            t = A.make_tileable(A.clean(mid))
            s0, s1 = A.seam_score(mid), A.seam_score(t)
            st["scene"] = sc
            ok = 0.05 < c["alpha_cover"] < 0.9 and s1 < 2
            return {"ok": ok, "cover": c["alpha_cover"], "seam_before": s0, "seam_after": s1,
                    "note": f"mid layer cover {c['alpha_cover']}, seam {s0} -> {s1}"}
        rec("parallax_layer_tileable", rep, layers)

        def texture():
            p = A.t2i(B.prompt("seamless texture of mossy stone bricks, flat front view, even light, fills the frame"), prefix="u_tex")
            t = A.make_tileable(p, "xy")
            sx, sy = A.seam_score(t, "x"), A.seam_score(t, "y")
            return {"ok": max(sx, sy) < 2, "note": f"seams x {sx} y {sy} (before {A.seam_score(p, 'x')}, {A.seam_score(p, 'y')})"}
        rec("texture_tile_xy", rep, texture)

        def inpaint():
            from PIL import Image
            import numpy as np
            src = A.on_colour(str(INPUTS / "hero.png"), "#808080")   # (a fixed sprite: the sword is inside this box)
            m = A.mask_box(src, [(0.6, 0.28, 0.82, 0.66)])
            out_ = A.inpaint("Replace the copper sword with a short steel battle axe held the same way, same art style, "
                             "bold dark outlines, flat cel shading", src, m)
            a0 = np.array(Image.open(src).convert("RGB")).astype(float)
            a1 = np.array(Image.open(out_).convert("RGB").resize(Image.open(src).size)).astype(float)
            mk = np.array(Image.open(m).convert("L")) > 128
            outside = float(np.abs(a1 - a0).max(-1)[~mk].mean())
            inside = float(np.abs(a1 - a0).max(-1)[mk].mean())
            return {"ok": outside < 2 and inside > 8, "note": f"mean change outside {outside:.2f}, inside {inside:.1f}"}
        rec("inpaint_local", rep, inpaint)

        def inpaint_alpha():
            src = str(INPUTS / "hero.png")
            m = A.mask_box(src, [(0.6, 0.28, 0.82, 0.66)])
            out_ = A.inpaint("Replace the copper sword with a short steel battle axe held the same way, same art style, "
                             "bold dark outlines, flat cel shading", src, m)
            i = _info(out_)
            c = A.check(out_)
            return {"ok": i["alpha"] and not c["problems"], "note": f"cover {i['cover']}, {c['problems'][:2]}"}
        rec("inpaint_keeps_transparency", rep, inpaint_alpha)

        def cutout():
            if not st.get("scene"):
                return {"ok": False, "note": "no scene"}
            opaque = A.on_colour(st.get("gob") or B.anchor, "#6a8fb0")
            c = A.cutout(opaque)
            i = _info(c)
            return {"ok": i["alpha"], "note": f"cover {i['cover']}"}
        rec("cutout_birefnet", rep, cutout)

        def export():
            r1 = A.fit(B.anchor, height=128, max_kb=60)
            r2 = A.fit(st["scene"], height=1080, max_kb=400) if st.get("scene") else {"kb": 0, "size": [0, 0]}
            r3 = A.fit(B.anchor, height=48, pixel=True, colors=16)
            ok = r1["kb"] <= 60 and r1["size"][1] == 128 and r2["kb"] <= 400 and r3["size"][1] == 48
            return {"ok": ok, "note": f"sprite {r1['size']} {r1['kb']}KB, scene {r2['size']} {r2['kb']}KB, pixel {r3['size']} {r3['kb']}KB"}
        rec("export_budget", rep, export)
    if reps:
        def upscale():
            p = A.upscale(str(INPUTS / "level_small.png"), 2)
            w = _info(p)["size"][0]
            return {"ok": w >= 736 * 1.9, "note": f"width 736 -> {w}"}
        rec("upscale_seedvr2", 0, upscale)

        def outpaint():
            src = str(INPUTS / "level_small.png")
            p = A.outpaint("Continue the forest scene to the right in the same style: more pine hills and another tree trunk.", src, right=256)
            from PIL import Image
            import numpy as np
            a0 = np.array(Image.open(src).convert("RGB")).astype(float)
            a1 = np.array(Image.open(p).convert("RGB")).astype(float)[:, :a0.shape[1]]
            d = float(np.abs(a1 - a0).mean())
            return {"ok": Image.open(p).width == 736 + 256 and d < 3, "note": f"old area mean change {d:.2f}"}
        rec("outpaint_keeps_old", 0, outpaint)
    if heavy and reps:   # minutes each: image -> 3D, and a looping animated background
        def model3d_raw():      # the old route, kept as the baseline: the side-view sprite straight in
            r = A.to_3d(str(INPUTS / "hero.png"), faces=15000, texture=2048)
            c = r["check"]
            return {"ok": not c["problems"], "note": f"{r['mb']} MB; {'; '.join(c['problems']) or 'no problems'}",
                    "glb": r["glb"], "views": r["views"], "check": c}
        rec("image_to_3d_from_sprite", 0, model3d_raw)

        def model3d():          # the skill's route: prep_3d (front 3/4 view) first, best candidate by check_3d
            best = None
            for cand in A.prep_3d(str(INPUTS / "hero.png"), seeds=1):
                r = A.to_3d(cand, faces=15000, texture=2048)
                c = r["check"]
                score = (len(c["problems"]), -c.get("silhouette_iou", 0))
                if best is None or score < best[0]:
                    best = (score, r)
            r = best[1]; c = r["check"]
            return {"ok": not c["problems"], "note": f"{r['mb']} MB; {'; '.join(c['problems']) or 'no problems'}",
                    "glb": r["glb"], "views": r["views"], "check": c}
        rec("image_to_3d", 0, model3d)

        def loop():
            src = str(INPUTS / "level_small.png")
            vids = [p for p in A.video("The camera is locked; only the clouds drift and the trees sway gently; same art "
                                       "style, no cuts.", first_frame=src, last_frame=src, seconds=3, aspect="21:9")
                    if p.lower().endswith(".mp4")]
            fr = A.video_frames(vids[0], every=1, limit=200) if vids else []
            if len(fr) < 4:
                return {"ok": False, "note": f"{len(fr)} frames"}
            from PIL import Image
            import numpy as np
            f0, fl, fm = (np.array(Image.open(fr[i]).convert("RGB")).astype(float) for i in (0, -1, len(fr) // 2))
            loop_gap, motion = float(np.abs(f0 - fl).mean()), float(np.abs(f0 - fm).mean())
            return {"ok": loop_gap < 8 and motion > 0.5, "note": f"{len(fr)} frames, first-last diff {loop_gap:.1f}, "
                    f"mid motion {motion:.1f}"}
        rec("video_loop_background", 0, loop)

        def anim():
            r = A.animate(str(INPUTS / "hero.png"), "runs in place, a fast exaggerated run cycle", frames=8, name="u_anim")
            from PIL import Image
            import numpy as np
            fs = [np.array(Image.open(p).convert("RGBA").resize((96, 128))).astype(float) for p in r["frames_png"]]
            spread = float(np.mean([np.abs(fs[i][..., 3] - fs[0][..., 3]).mean() for i in range(1, len(fs))]))
            return {"ok": r["frames"] == 8 and spread > 10 and r["kb"] <= 300,
                    "note": f"{r['frames']} frames, pose spread {spread:.1f} (alpha change vs frame 1), {r['kb']} KB"}
        rec("animate_from_sprite_video", 0, anim)
    raw = {"when": time.strftime("%Y-%m-%d %H:%M"), "rows": rows}
    out.write(UNITS_RAW).write_text(json.dumps(raw, indent=1), encoding="utf-8")
    return raw


def units_report(raw: dict) -> str:
    rows = raw.get("rows", [])
    lines = [f"comfy_game_art units: {raw.get('when', '?')} (comfy.art recipes on ComfyUI, no LLM)"]
    for name in dict.fromkeys(r["recipe"] for r in rows):
        rs = [r for r in rows if r["recipe"] == name]
        ok = sum(r["ok"] for r in rs)
        med = statistics.median(r["seconds"] for r in rs)
        crash = sum(bool(r.get("crash") or r.get("after_crash")) for r in rs)
        lines.append(f"  {name:32s} {ok}/{len(rs)} ok, median {med:.0f}s" + (f" ({crash} hit a ComfyUI crash)" if crash else "") + "".join(
            f"\n      #{r['rep']} FAIL: {r.get('note') or r.get('error')}" for r in rs if not r["ok"]))
    cons = [r for r in rows if r["recipe"] == "edit_from_anchor_consistency" and "ref" in r]
    if cons:
        lines.append(f"  style_match to the anchor: from the anchor median {statistics.median(r['ref'] for r in cons):.3f}, "
                     f"plain prompt median {statistics.median(r['plain'] for r in cons):.3f}")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------- stage: turns
def _comfy_wait(limit: float = 900) -> bool:
    """ComfyUI crashed (it can, under RAM pressure): wait for it to come back - restarted by hand or by your launcher."""
    import urllib.request
    url = os.environ.get("JEVH_COMFY_URL", "http://127.0.0.1:8188").rstrip("/")
    t0 = time.time()
    hook = os.environ.get("COMFY_RESTART_CMD")   # e.g. a script that runs your ComfyUI launcher
    if hook:
        os.system(hook)
    while time.time() - t0 < limit:
        try:
            urllib.request.urlopen(f"{url}/system_stats", timeout=3).read()
            return True
        except Exception:  # noqa: BLE001
            time.sleep(5)
    return False


def make_cfg(where: Path, arm: str):
    from jevh.config import load_config
    cfg = load_config()
    shutil.rmtree(where, ignore_errors=True)
    cfg.workspace = where / "ws"
    cfg.personas_dir = where / "personas"
    cfg.personas_dirs = [cfg.personas_dir]
    shutil.copytree(ROOT / "personas", cfg.personas_dir, ignore=shutil.ignore_patterns("learned"))
    skills = where / "skills"
    shutil.copytree(ROOT / "skills", skills, ignore=shutil.ignore_patterns(*([SKILL] if arm == "noskill" else []), "_lessons"))
    cfg.skills_dirs = [skills]
    if arm == "noskill":   # the harness before this change: no pointer to the skill in the persona or the tool guide
        pf = cfg.personas_dir / "comfyui_manager.yaml"
        pf.write_text(re.sub(r"\n  Game art \(sprites.*?any asset\.", "", pf.read_text(encoding="utf-8"), flags=re.S),
                      encoding="utf-8")
    return cfg


def _tool_guide(arm: str) -> None:
    from jevh import tools as T
    info = T.TOOLS["comfy"]
    if not hasattr(_tool_guide, "orig"):
        _tool_guide.orig = info.guide
    guide = _tool_guide.orig if arm == "skill" else _tool_guide.orig.split("\ncomfy.art:")[0]
    T.TOOLS["comfy"] = type(info)(**{**info.__dict__, "guide": guide}) if hasattr(info, "__dict__") else info


def one_run(case: dict, arm: str, rep: int) -> dict:
    from jevh.orchestrator import Harness
    where = RUNS / f"{case['id']}_{arm}_{rep}"
    cfg = make_cfg(where, arm)
    _tool_guide(arm)
    files = where / "files"
    files.mkdir(parents=True, exist_ok=True)
    for n in case.get("inputs", []):
        shutil.copy(INPUTS / n, files / n)
    events: list = []
    t0 = time.time()
    h = Harness(cfg, on_event=lambda k, d: events.append((time.time() - t0, k, d)))
    h.learning = False
    box: dict = {}

    def run():
        try:
            box["r"] = h.turn(case["prompt"].format(dir=files.as_posix()), force="comfyui_manager")
        except BaseException as e:  # noqa: BLE001
            box["error"] = f"{type(e).__name__}: {e}"[:300]
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(HARD_LIMIT)
    timed_out = th.is_alive()
    if timed_out:
        h.cancel()
        th.join(60)
    r = box.get("r")
    codes = [str(d.get("code", ""))[:4000] for _, k, d in events if k == "code"]
    read_skill = any(f"'{SKILL}'" in c or f'"{SKILL}"' in c for c in codes)
    used_art = any("comfy.art" in c or "comfy_art" in c for c in codes)
    delivered = [p for p in (r.artifacts if r else []) if _img(p) and Path(p).is_file()]
    art_dir = Path(cfg.workspace)
    all_made = sorted({str(p) for p in art_dir.rglob("*") if p.is_file() and p.stat().st_mtime >= t0 - 1} |
                      {str(p) for p in files.rglob("*") if p.is_file() and p.stat().st_mtime >= t0 - 1})
    if not delivered:   # it named nothing: the newest few pictures it made
        delivered = [p for p in all_made if _img(p) and "/sessions/" in Path(p).as_posix()][-6:]
    try:
        spec = spec_check(case, delivered[:12], files, (r.artifacts if r else []) + all_made)
    except Exception as e:  # noqa: BLE001
        spec = {"ok": False, "why": [f"check failed: {e}"[:200]], "n": 0}
    usage = (r.usage or {}) if r else {}
    by = usage.get("by_kind", {}) if isinstance(usage, dict) else {}
    keep = where / "deliverables"
    keep.mkdir(exist_ok=True)
    kept = []
    for i, p in enumerate(delivered[:12]):
        dest = keep / f"{i:02d}_{Path(p).name}"
        shutil.copy(p, dest)
        kept.append(str(dest))
    crashed = any("not reachable" in str(d.get("text", d))[:6000] for _, k, d in events if k == "output")
    h.mcp.close()
    return {"id": case["id"], "split": case["split"], "kind": case["kind"], "arm": arm, "rep": rep,
            "seconds": round(time.time() - t0, 1), "error": box.get("error"), "timed_out": timed_out,
            "answer": (r.answer if r else "")[:600], "steps": sum(k == "code" for _, k, _ in events),
            "read_skill": read_skill, "used_art": used_art,
            "delivered": kept, "spec": spec, "comfy_crash": crashed,
            "tokens": {"input": sum(v.get("input", 0) for v in by.values()), "output": sum(v.get("output", 0) for v in by.values())}}


def turns(cases: list[dict], arms: list[str], reps: int, out, fresh: bool) -> dict:
    src = out.read(TURNS_RAW)
    raw = json.loads(src.read_text(encoding="utf-8")) if src.is_file() and not fresh else {"rows": []}
    from jevh.config import load_config
    cfg = load_config()
    raw["worker"] = str((cfg.models.get("strong") or {}).get("model", "?"))
    done = {(r["id"], r["arm"], r["rep"]) for r in raw["rows"]}
    jobs = [(c, a, n) for n in range(reps) for c in cases for a in arms if (c["id"], a, n) not in done]
    random.Random(7).shuffle(jobs)   # (arms interleaved: a slow hour of the shared model hits both)
    for c, a, n in jobs:
        _comfy_wait()
        print(f"{c['id']} [{a}] #{n} ...", flush=True)
        row = one_run(c, a, n)
        for retry in range(2):   # ComfyUI (or the GPU driver under it) crashed mid-turn: not the arm's fault, run it again
            if not row["comfy_crash"]:
                break
            print(f"  ComfyUI crashed during the turn: waiting for it, then running the case again ({retry + 1}/2)", flush=True)
            raw.setdefault("crashes", []).append({"id": c["id"], "arm": a, "rep": n, "when": time.strftime("%H:%M")})
            if not _comfy_wait():
                break
            row = one_run(c, a, n)
        raw["rows"].append(row)
        raw["when"] = time.strftime("%Y-%m-%d %H:%M")
        out.write(TURNS_RAW).write_text(json.dumps(raw, indent=1), encoding="utf-8")
        print(f"  -> spec {'ok' if row['spec']['ok'] else row['spec']['why']}, read skill {row['read_skill']}, "
              f"{row['seconds']:.0f}s, {row['steps']} steps" + (f", ERROR {row['error']}" if row["error"] else ""), flush=True)
    return raw


def turns_report(raw: dict, holdout: bool) -> str:
    rows = [r for r in raw.get("rows", []) if (r["split"] == "holdout") == holdout]
    lines = [f"comfy_game_art turns: {raw.get('when', '?')}, worker {raw.get('worker', '?')}" + (" (HELD OUT)" if holdout else "")
             + (f"; {len(raw.get('crashes', []))} turns re-run after a ComfyUI crash" if raw.get("crashes") else "")]
    if not rows:
        return "\n".join(lines + ["  (no runs)"])
    fails = []
    for kind in ("fires", "must_not", "regression"):
        ks = [r for r in rows if r["kind"] == kind]
        if not ks:
            continue
        lines.append(f"\n== {kind}: spec met (transparency, frames, seams, sizes...) / read the skill / median s / tokens in+out")
        for arm in ("skill", "noskill"):
            at = [r for r in ks if r["arm"] == arm]
            if not at:
                continue
            ok = sum(r["spec"]["ok"] for r in at)
            rd = sum(r["read_skill"] for r in at)
            sec = statistics.median(r["seconds"] for r in at)
            tok = statistics.median(r["tokens"]["input"] + r["tokens"]["output"] for r in at)
            errs = sum(bool(r["error"] or r["timed_out"]) for r in at)
            lines.append(f"  {arm:8s} {ok}/{len(at)} spec, read skill {rd}/{len(at)}, {sec:.0f}s, {tok:.0f} tok, "
                         f"{errs} errors/timeouts, {sum(r['comfy_crash'] for r in at)} ComfyUI crashes")
            fails += [f"{arm}/{r['id']}#{r['rep']}: {'; '.join(r['spec']['why'])}" for r in at if not r["spec"]["ok"]]
    lines.append("\n== per case: spec met skill vs noskill")
    for cid in dict.fromkeys(r["id"] for r in rows):
        s = [r for r in rows if r["id"] == cid and r["arm"] == "skill"]
        n = [r for r in rows if r["id"] == cid and r["arm"] == "noskill"]
        lines.append(f"  {cid:16s} skill {sum(r['spec']['ok'] for r in s)}/{len(s)}  noskill {sum(r['spec']['ok'] for r in n)}/{len(n)}")
    if fails:
        lines.append("\n== failing runs")
        lines += [f"  {f}" for f in fails]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------- stage: judge
RUBRIC = """You are an art director at a top game studio, judging two sets of game art made for the same request.
The request was:

{request}

Each set is one contact sheet (transparent pictures are shown on a grey checkerboard). Judge which set a premium
("AAA") game would rather ship: does it do what was asked (kind of asset, transparency, frames, tiling, title text);
quality of the drawing (anatomy, clean edges, no artefacts); art direction (one consistent style and palette across
the set, readable silhouettes at game size, the play layer standing out from backgrounds); and how ready it is to drop
into a game. Do not reward quantity for its own sake. Answer with JSON only:
{{"better": "A" | "B" | "tie", "why": "<one sentence>"}}"""


def judge(raw_turns: dict, judge_model: str, out, holdout: bool | None) -> dict:
    import base64
    from jevh.config import load_config
    from jevh.llm import make_llm
    from jevh.personas import load_personas
    from jevh.tools import comfy_art as A
    cfg = load_config()
    personas = load_personas(cfg.personas_dirs)
    persona = personas.get("comfyui_manager") or next(iter(personas.values()))
    block = {**{k: v for k, v in persona.model.items() if k != "fallback"}, **(cfg.models.get(judge_model) or {})}
    llm = make_llm(block, cfg.providers)
    byid = {c["id"]: c for c in CASES}
    src = out.read(JUDGE_RAW)
    saved = json.loads(src.read_text(encoding="utf-8")) if src.is_file() else {"rows": []}
    have = {(r["id"], r["rep"]) for r in saved["rows"]}
    rows = [r for r in raw_turns.get("rows", []) if holdout is None or (r["split"] == "holdout") == holdout]
    sheets = RUNS / "judge_sheets"
    sheets.mkdir(parents=True, exist_ok=True)
    for (cid, rep) in sorted({(r["id"], r["rep"]) for r in rows}):
        pair = {r["arm"]: r for r in rows if r["id"] == cid and r["rep"] == rep}
        if set(pair) != {"skill", "noskill"} or (cid, rep) in have:
            continue
        img = {}
        for arm, r in pair.items():
            paths = [p for p in r["delivered"] if Path(p).is_file()]
            img[arm] = A.contact(paths, name=f"judge_{cid}_{rep}_{arm}", cols=3, cell=420,
                                 labels=[f"{i + 1}" for i in range(len(paths))]) if paths else None
            if img[arm]:
                dest = sheets / Path(img[arm]).name
                shutil.move(img[arm], dest)
                img[arm] = str(dest)

        def ask(first, second):
            content = [{"type": "text", "text": RUBRIC.format(request=byid[cid]["prompt"].format(dir="(their folder)"))}]
            for tag, arm in (("A", first), ("B", second)):
                content.append({"type": "text", "text": f"=== Set {tag} ===" + ("" if img[arm] else " (nothing delivered)")})
                if img[arm]:
                    data = base64.b64encode(Path(img[arm]).read_bytes()).decode("ascii")
                    content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{data}"}})
            content.append({"type": "text", "text": "Now answer with the JSON only."})
            text = llm.chat([{"role": "user", "content": content}]).text
            m = re.search(r"\{.*\}", text, re.S)
            try:
                v = json.loads(m.group(0)) if m else {}
            except ValueError:
                v = {}
            v["raw"] = text[-400:]
            return v
        print(f"judging {cid}#{rep} ...", flush=True)
        sk_first, ns_first = ask("skill", "noskill"), ask("noskill", "skill")
        v1 = {"A": "skill", "B": "noskill"}.get(sk_first.get("better"), "tie")
        v2 = {"A": "noskill", "B": "skill"}.get(ns_first.get("better"), "tie")
        saved["rows"].append({"id": cid, "rep": rep, "split": pair["skill"]["split"], "kind": pair["skill"]["kind"],
                              "skill_first": sk_first, "noskill_first": ns_first, "orders": [v1, v2],
                              "winner": v1 if v1 == v2 else "tie", "sheets": img})
        saved["judge"] = f"{judge_model} ({getattr(llm, 'name', '?')})"
        out.write(JUDGE_RAW).write_text(json.dumps(saved, indent=1), encoding="utf-8")
    return saved


def judge_report(saved: dict) -> str:
    rows = saved.get("rows", [])
    lines = [f"comfy_game_art blind judge: {len(rows)} pairs, both orders, judge {saved.get('judge', '?')}"]
    for split in ("tune", "holdout"):
        for kind in ("fires", "must_not", "regression"):
            rs = [r for r in rows if r["split"] == split and r["kind"] == kind]
            if not rs:
                continue
            w = {x: sum(r["winner"] == x for r in rs) for x in ("skill", "noskill", "tie")}
            lines.append(f"  {split}/{kind}: skill wins {w['skill']}, noskill wins {w['noskill']}, ties {w['tie']}")
    lines.append("  per pair (A=skill first | A=noskill first):")
    lines += [f"    {r['id']}#{r['rep']}: {r['winner']} ({r['orders'][0]} | {r['orders'][1]}) - "
              f"{str(r['skill_first'].get('why', ''))[:120]}" for r in rows]
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------- main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--stage", choices=["units", "turns", "judge"], default="turns")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--holdout", action="store_true", help="the held-out cases only")
    ap.add_argument("--cases", default="", help="comma-separated case ids")
    ap.add_argument("--arms", default="skill,noskill")
    ap.add_argument("--judge", default="strong", help="the models: entry that judges (default strong)")
    ap.add_argument("--fresh", action="store_true")
    ap.add_argument("--merge", action="append", default=[], metavar="DIR",
                    help="judge: also read the turns saved in this --out folder (one process per arm, run side by side)")
    ap.add_argument("--heavy", action="store_true", help="units: also image -> 3D and a looping video (minutes each)")
    ap.add_argument("--offline", action="store_true", help="the reports again from the saved results")
    _out.add_args(ap)
    a = ap.parse_args(argv)
    out = _out.Out.of(a)
    # this process's own files (frame slices, contact sheets) go in the bench's folder: never into a harness session's
    # artifacts that a shell started from the dashboard has set (the REPL of each turn gets its own from the harness)
    os.environ["JEVH_ARTIFACTS"] = str(RUNS / ("units" if a.stage == "units" else "checks"))
    from jevh.tools import comfy
    comfy.ARTIFACTS = Path(os.environ["JEVH_ARTIFACTS"])
    comfy.ARTIFACTS.mkdir(parents=True, exist_ok=True)
    if a.offline:
        parts = []
        for path, fn in ((UNITS_RAW, units_report), (TURNS_RAW, None), (JUDGE_RAW, judge_report)):
            src = out.read(path)
            if not src.is_file():
                parts.append(f"(no saved {path.name})")
                continue
            data = json.loads(src.read_text(encoding="utf-8"))
            parts.append(fn(data) if fn else turns_report(data, False) + "\n\n" + turns_report(data, True))
        print("\n\n".join(parts))
        return 0
    if a.stage == "units":
        raw = units(a.reps, out, a.heavy)
        print("\n" + units_report(raw))
        return 0
    if a.stage == "judge":
        srcs = [out.read(TURNS_RAW)] + [Path(d) / "bench" / TURNS_RAW.name if (Path(d) / "bench").is_dir()
                                        else Path(d) / TURNS_RAW.name for d in a.merge]
        rows = []
        for src in srcs:
            if src.is_file():
                rows += json.loads(src.read_text(encoding="utf-8")).get("rows", [])
        if not rows:
            raise SystemExit(f"no turns saved at {srcs}: run --stage turns first")
        seen, merged = set(), []
        for r in rows:   # (the same run saved twice: keep the first)
            if (r["id"], r["arm"], r["rep"]) not in seen:
                seen.add((r["id"], r["arm"], r["rep"]))
                merged.append(r)
        saved = judge({"rows": merged}, a.judge, out, True if a.holdout else None)
        print("\n" + judge_report(saved))
        return 0
    cases = [c for c in CASES if (c["split"] == "holdout") == a.holdout]
    if a.cases:
        want = set(a.cases.split(","))
        cases = [c for c in CASES if c["id"] in want]
    raw = turns(cases, [x for x in a.arms.split(",") if x], a.reps, out, a.fresh)
    text = turns_report(raw, False) + "\n\n" + turns_report(raw, True)
    out.write(SUMMARY).write_text(text, encoding="utf-8")
    print("\n" + text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
