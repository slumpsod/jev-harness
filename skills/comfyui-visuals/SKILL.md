---
name: comfyui-visuals
description: Premium game art and visuals with local ComfyUI - art direction (style bible, palette, anchor), sprites and enemies with transparent backgrounds, animation sprite sheets, side-scroller level scenes and parallax layers, tiles, icons and UI, store capsules and key art, inpaint/outpaint/upscale/relight fixes, image to 3D models, video backgrounds and trailers, and packing it all for a browser game.
---
# Game art with ComfyUI (comfy.art)

Everything here goes through `comfy.art` in your REPL (help(comfy.art.t2i) etc. shows the arguments). Each call
returns the path of a saved file. Model: Qwen Image 2.1 on the 4080: ~10-20 s per megapixel, so make 3-4 candidates
and keep the best (`best()` ranks them). Seeds change results a lot: when one looks wrong, try 2-3 new seeds before
rewriting the prompt. Run ONE job at a time (never threads): ComfyUI shares RAM with the local LLM and can crash.

## Step 1 - art direction FIRST (never skip, never generate an asset before it)

A game looks premium when every asset obeys one direction. Decide it, write it, then make one anchor picture.

1. Write the bible. Choose each field on purpose, from the game's genre, mood and what it must read like at
   game size. The example below is one game's bible: write THIS game's own style, palette and light (a neon city,
   a desert, a cute robot world each need different ones) - never copy the example's words. If the game already has code art (a side-kit game's `game/content/art.js`, `levels.js` themes),
   take the palette from it so the new art fits the game that was designed.
   ```python
   B = comfy.art.bible("Ember Woods",
       style="hand-painted 2D, bold dark outlines, flat cel shading with one shadow tone, chunky readable shapes",
       palette=["#1a1a22", "#2e4a52", "#3fb3a6", "#c8692a", "#f2c46b", "#f6e7d0", "#7b5aa6"],   # 5-10 hex
       light="warm key light from the upper left, cool shadows", camera="orthographic side view",
       silhouettes="hero and enemies readable as solid black shapes at 64 px tall; enemies angular, hero round",
       world="autumn fantasy forest kingdom at dusk", avoid="no text, no watermark, no frame, no ground shadow")
   B.save("art_bible.json")
   ```
   Palette: 1-2 darks (outlines, shadows), 2-3 mids, 1-2 lights, 1-2 accents for things the player must notice
   (pickups, danger). Accents appear nowhere in the background. Backgrounds: lower contrast and cooler than
   anything the player touches - the play layer must pop. `B.prompt()` puts the palette in as colour NAMES (hex
   codes in a prompt are ignored or drawn literally) - never paste hex codes or the silhouette rule into prompts
   yourself: "readable as black shapes" made the model draw a black silhouette. Silhouettes are for checking.
2. Make the anchor: the hero (or the key object) in the full style, 4 seeds, `alpha=True`:
   `c = [comfy.art.t2i(B.prompt("the hero: a small fox knight in teal armour, full body, idle"), alpha=True) for _ in range(4)]`
   Look at all 4 (`look_at(comfy.art.contact(c), "which of these 4 best fits: STYLE? which have broken
   anatomy?")`), pick the one that best matches the bible, set `B.anchor = path; B.save("art_bible.json")`.
   Every later asset copies the anchor's look: make it with `edit(B.ref_prompt(...), [B.anchor], ...)`, not
   t2i - measured, assets made from the anchor match it 2-3x better than the same words alone.
3. Check each asset against the bible (below) before you use it.

## Step 2 - recipes

`t2i(prompt, aspect, mp, alpha)` makes from text. `edit(prompt, [images], aspect=None, alpha=False)` makes from
reference pictures, named <image1>, <image2>... in the prompt. Consistency comes from passing the anchor to edit().

| job | call |
|---|---|
| hero / anchor | `t2i(B.prompt("..., full body, side view facing right, idle pose"), alpha=True)` |
| enemy, NPC, prop in the same look | `edit(B.ref_prompt("a goblin bandit, full body, side view facing left"), [B.anchor], aspect="1:1", alpha=True)` |
| animation with strong motion (run, attack, jump) | `animate(hero_png, "runs in place, a fast exaggerated run cycle", frames=8, height=128)` -> sheet png + json (video route, ~40 s, loops) |
| animation, subtle (idle, walk, blink) or many poses at once | `edit(SHEET, [hero], aspect="21:9", mp=1.5, alpha=True)` -> `frames(sheet, n=6)` -> `pack(frames, height=128)` |
| level scene (one picture) | `t2i(B.prompt(SCENE), aspect="21:9", mp=2.0)` |
| parallax layers | the scene above, then one `edit(LAYER, [scene], resolution=0, alpha=...)` per layer, then `make_tileable` |
| tileable ground / wall texture | `t2i(B.prompt("seamless texture of mossy stone bricks, flat front view, even light"))` -> `make_tileable(p, "xy")` |
| tileset (platform pieces) | `edit(B.ref_prompt("a 2D platformer tileset sheet: a 4 by 2 grid of separate square tiles with gaps: ..."), [B.anchor], aspect="16:9", alpha=True)` -> `grid(sheet, 4, 2)` |
| icons, pickups, HUD | one per call, `edit(B.ref_prompt("a game icon of a gold coin, centered, big simple shape"), [B.anchor], aspect="1:1", alpha=True)` |
| UI panel / button | `t2i(B.prompt("a game UI panel frame, ornate wooden border, empty middle, front view"), alpha=True)` |
| store capsule / key art | `t2i(KEY_ART, aspect="16:9", mp=2.0, cfg=2, negative="blurry text, misspelled")` then `upscale` |
| fix one part | `inpaint("what it should be", image, mask_box(image, [(x0,y0,x1,y1)]))` - pixels outside the box never change; a transparent sprite stays transparent. Make the box cover the whole part (and where the new part will reach) |
| make it wider / taller | `outpaint("continue the scene ...", image, right=512)` |
| sharper, bigger | `upscale(image, 2)` (SeedVR2; keeps alpha; not for pixel art) |
| relight, restyle, recolour | `edit("Relight <image1>: moonlight from the right, blue shadows, keep everything else identical", [img], resolution=0)`; `recolour(img, B.palette, 0.4)` |
| remove a background | prefer `alpha=True`; else `cutout(image)` (BiRefNet) |
| 3D model | never from a side-view sprite (it gives a flat, broken model): `c = prep_3d(hero)` (front 3/4 view, even light; look_at, pick one) -> `m = to_3d(c[0], faces=15000, texture=2048)` (~7 min) -> `m["check"]["problems"]` must be empty and `look_at(m["views"], "is this one whole, solid figure that looks like the picture from every side?")`. For the web: faces=5000, texture=1024, say the textures still need compressing |
| animated background / cutscene / trailer shot | `video(MOTION, first_frame=scene, last_frame=scene, seconds=4, aspect="21:9")` (same first+last = loop; ~75 s; say "the camera is locked" for backgrounds). For the game: webm/mp4 under 2 MB, or `video_frames()` for a few frames |

### Prompt patterns (fill in; keep the bible's words)
- Sprite: "SUBJECT, full body, side view facing right, POSE, centered, whole figure visible with space around it,
  no ground line, no shadow, no text". Always `alpha=True`.
- SHEET: "A game sprite sheet of the exact character from <image1> (same design, same colours, same art style),
  ACTION animation, 6 frames in one horizontal row, evenly spaced, same size and scale in every frame, side view
  facing right, a full ACTION cycle: KEY POSES. Feet on the same baseline. No ground line, no shadow, no text."
  Key poses - run: contact, down, passing, up, contact, passing; attack: anticipation, wind-up, strike, follow-
  through, recover, idle; idle: breathe in/out (4 frames). Add "exaggerated, clearly different poses in every
  frame (legs far apart at contact, one knee high at passing)": without it the frames come out nearly the same.
- SCENE: "2D side-scroller game level background, side view, orthographic, wide panorama: SETTING. Far layer: SKY
  and DISTANT SHAPES. Middle layer: ... Near layer: ... Clear separation of depth planes, atmospheric perspective,
  STYLE. Keep the lower fifth simple and dark (the play area sits there). No characters, no text, no UI."
- LAYER (one call each, from the scene as <image1>, `resolution=0`):
  far (opaque, alpha=False): "Extract only the far background layer from <image1>: the sky, clouds and distant
  mountains. Remove everything nearer and paint the sky continuing behind where it was. Same colours, same style."
  mid / near (alpha=True): "Extract only the middle depth layer from <image1>: THE HILLS, TREES, TOWER, exactly as
  drawn, same position and colours, spanning the full width edge to edge. Remove the sky, the far mountains and the
  near layer."
- Key art / capsule: composition first ("hero on the left third, boss looming on the right, title space at the
  top"), then the title in quotes if text is wanted ("the title text \"EMBER WOODS\" in a bold carved-wood logo").

## Step 3 - check every result (do not skip; a premium set is one where nothing is off)

1. `r = comfy.art.check(path, B)` (`layer=True` for parallax layers and tiles) -> `r["problems"]` must be empty:
   transparent background present, not cut off at the edge, no stray specks (`clean(path)` fixes), contrast,
   `palette_fit` (hues on the palette) and `style_match` (colours like the anchor). For several candidates of one
   asset: `ranked = comfy.art.best(paths, B)`; take `ranked[0]["path"]` after looking at it.
2. Look: `look_at(comfy.art.on_colour(path), "Is this ONE whole SUBJECT, side view, in this style: STYLE? List
   any extra limbs, broken hands, wrong facing, text, cut-off parts, or a halo around it.")`. For a set, look at
   `contact([...])` once and ask which one does not match the others.
3. Sheets: `gif(frames)` and look - same size in every frame, no frame missing a part, feet on one line.
4. Tiles and parallax: `seam_score(p)` < 2 and `look_at(tile_preview(p, 3), "is there a visible seam or an
   obvious repeat?")`.
5. 3D: `check_3d(glb, input_png)` -> "problems" empty (model in one piece, outline matches the picture, no dark
   texture holes), and look at `render_3d(glb)`. A file that came out is not a model that works.
6. Fail -> new seed (cheap), then a more exact prompt, then inpaint the broken part. Never ship a failing asset.

## Step 4 - into the game (browser, canvas/WebGL)

Sizes (logical game pixels; store 2x for sharp high-DPI screens, draw at 1x):
- Side-kit view 960x540, tile 40. Player drawn ~64-80 px tall (hitbox ~30x44), enemies 40-90, boss 200-300.
- Parallax: far 1920x1080 (opaque webp), mid/near 2880-3840 wide x 1080 (webp with alpha), tileable on x.
- Icons/HUD: 32-64 px (store 64-128). Capsules (Steam): header 920x430, small 462x174, main 1232x706,
  vertical 748x896, library hero 3840x1240 (no text), library 600x900 (logo on it).
Export with `fit(path, height=..., max_kb=..., out="game/art/NAME.png|webp")`: it crops to the subject, scales,
compresses and warns when over budget. PNG for sprites/sheets/UI/pixel art, WebP for scenes and layers.
Pixel-art look: generate normally, then `fit(..., height=48, pixel=True, colors=16)`.
Budget: whole game art <= 6 MB; one sprite sheet <= 300 KB; one parallax layer <= 400 KB; icons <= 20 KB.

Sprite sheets: `pack(frames, height=H*2, name="hero_run")` writes hero_run.png + hero_run.json
({cell:[w,h], frames:[{x,y,w,h}], fps, anchor:[x,y] = feet}). Drawing (canvas, art stored at 2x):
```js
// sprite frame i at feet position (x, y), facing left = flip
const f = sheet.frames[i], s = 0.5;
ctx.save(); ctx.translate(x, y); if (face < 0) ctx.scale(-1, 1);
ctx.drawImage(img, f.x, f.y, f.w, f.h, -sheet.anchor[0] * s, -sheet.anchor[1] * s, f.w * s, f.h * s);
ctx.restore();
// parallax: far -> near, each layer tileable on x, speed 0.1 / 0.35 / 0.7 of the camera
for (const L of layers) {
  const h = VH, w = L.img.width * (VH / L.img.height);   // the 2x image drawn at the view's height
  let x = -((cam.x * L.speed) % w); if (x > 0) x -= w;
  for (; x < VW; x += w) ctx.drawImage(L.img, x, 0, w, h);
}
```

## Upgrading a finished game's art (studio hand-off, side kit)

The game was designed with code art in `game/content/art.js`; keep its look as the brief, replace the drawing.
1. Read art.js and levels.js: list every slot drawn (backdrop per level theme, solid, hazard, player, each enemy
   kind, boss, pickup, checkpoint, exit, projectile, heart, coinIcon), its size in game px, and the colours used
   (`theme`, fillStyle hex). Build the bible from those colours and the game's mood. Anchor = the player.
   Sizes come from the code: draw each sprite at the size the code art drew it (look at the hitbox w/h).
2. Make each asset with the recipes, check it, export to `game/art/` with `fit`. Write
   `game/art/manifest.json`: {slot: {"file", "w", "h", "anchor", "frames"?, "fps"?}}.
3. In art.js, load images in `prepare(level)` (`new Image()`; `img.src = 'art/' + file`) and draw them with
   `ctx.drawImage` in each slot; keep the old code drawing as the fallback while an image is not loaded. Animate
   from the game state (`p.runPhase`, `attackT`, `hurtT`: hurt = flash, not new frames). Never call
   getImageData on these images (file:// taints the canvas).
4. Run the game's checker/player bot again: the art must not change hitboxes or readability. Compare a
   screenshot before and after with look_at: is the player still the easiest thing to see?

Always end with a contact sheet of what you made (`contact(paths, labels=[...])`) in final().
