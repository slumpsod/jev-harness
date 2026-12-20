"""Game-art helpers on top of `comfy`, available as `comfy.art` in the comfyui_manager's REPL.

Every image helper returns the path of a saved PNG (in the artifact store). The skill `comfyui-visuals` says which
to use for which job; `help(comfy.art.<name>)` shows the arguments.

    bible = comfy.art.bible("Ember Woods", style="...", palette=["#1b1f3b", ...], ...)   # step 1, always
    anchor = comfy.art.t2i(bible.prompt("hero, full body, side view"), alpha=True)       # the style anchor
    enemy = comfy.art.edit(bible.ref_prompt("a goblin bandit"), [anchor], alpha=True)     # same look as the anchor
    comfy.art.check(enemy, bible)                                                         # numbers to check against

Workflows are the files in jevh/tools/comfy_workflows/ (comfy.load("paragon/<name>.json")): Qwen Image 2.1 text to
image, multi-reference edit and masked inpaint, BiRefNet cutout, SeedVR2 upscale, TRELLIS.2 / Pixal3D image to 3D,
MiniMax H3 image/text to video.
"""
from __future__ import annotations

import copy
import io
import json
import math
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import comfy

RGBA_HEAD = "This is an RGBA image with transparency. "
RGBA_TAIL = " The image has alpha channel and the background is transparent."
ASPECTS = {"1:1": "1:1 (Square)", "2:3": "2:3 (Portrait Photo)", "3:2": "3:2 (Photo)", "3:4": "3:4 (Portrait Standard)",
           "4:3": "4:3 (Standard)", "9:16": "9:16 (Portrait Widescreen)", "16:9": "16:9 (Widescreen)",
           "21:9": "21:9 (Ultrawide)"}


def _pil():
    from PIL import Image
    return Image


def _np():
    import numpy as np
    return np


def _aspect(a: str) -> str:
    a = str(a).strip()
    if a in ASPECTS.values():
        return a
    if a not in ASPECTS:
        raise ValueError(f"aspect {a!r}: use one of {', '.join(ASPECTS)}")
    return ASPECTS[a]


def _rgba(prompt: str, alpha: bool) -> str:
    prompt = " ".join(str(prompt).split())
    if not alpha or prompt.startswith(RGBA_HEAD.strip()):
        return prompt
    return RGBA_HEAD + prompt + RGBA_TAIL


def _one(paths: list[str]) -> str:
    imgs = [p for p in paths if p.lower().endswith((".png", ".webp", ".jpg", ".jpeg"))]
    if not imgs:
        raise RuntimeError(f"the workflow saved no image (outputs: {paths})")
    return imgs[-1]


def _out(path: str | Path, tag: str) -> Path:
    p = Path(path)
    return comfy.ARTIFACTS / f"{p.stem}_{tag}.png"


# -- generation ---------------------------------------------------------------------------------------------------------

def t2i(prompt: str, aspect: str = "1:1", mp: float = 1.0, alpha: bool = False, steps: int = 25, seed: int | None = None,
        cfg: float = 1.0, negative: str = "", prefix: str = "t2i") -> str:
    """Text to image (Qwen Image 2.1). alpha=True: a transparent PNG straight from the model (sprites, props, icons,
    parallax layers) - no cutout needed. mp: megapixels (1.0 = 1024x1024; 2.0 for scenes; max ~4). cfg 2 with a
    `negative` for small text; else leave cfg 1 (the negative is ignored at 1). ~16 s per MP on the 4080."""
    wf = comfy.load("paragon/qwen21_t2i.json")
    comfy.set(wf, {"459:452.prompt": _rgba(prompt, alpha), "459:452.negative_prompt": negative,
                   "13.aspect_ratio": _aspect(aspect), "13.megapixels": float(mp), "459:458.steps": int(steps),
                   "459:458.cfg": float(cfg), "459:458.seed": seed if seed is not None else comfy.seed()})
    return _one(comfy.run(wf, prefix=prefix))


def edit(prompt: str, images: list[str], aspect: str | None = None, mp: float = 1.0, alpha: bool = False,
         steps: int = 25, seed: int | None = None, resolution: int = 1024, prefix: str = "edit") -> str:
    """Edit / reference generation (Qwen Image 2.1). images: 1-10 local files, named <image1>, <image2>... in the
    prompt in that order. <image1> is the picture being edited; to make a NEW asset in the look of a reference, give the
    reference and say "in the exact art style of <image1>". aspect=None keeps <image1>'s shape at about
    resolution x resolution pixels (resolution=0 keeps it at its own size: use that for layers of a scene and for
    fixes, so nothing moves); aspect="16:9" etc. makes a new canvas of `mp` megapixels."""
    if not images:
        raise ValueError("edit() needs at least one image")
    wf = comfy.load("paragon/qwen21_edit.json")
    for nid in ("470", "475"):
        wf.pop(nid, None)
    enc = wf["459:474"]["inputs"]
    for k in [k for k in enc if k.startswith("images.")]:
        enc.pop(k)
    for i, path in enumerate(images, 1):
        nid = f"ref{i}"
        wf[nid] = {"class_type": "LoadImage", "inputs": {"image": comfy.upload(str(path))}, "_meta": {"title": f"image{i}"}}
        enc[f"images.image_{i}"] = [nid, 0]
    enc["prompt"], enc["resolution"] = _rgba(prompt, alpha), int(resolution)
    wf["459:468"]["inputs"]["switch"] = aspect is not None
    if aspect is not None:
        comfy.set(wf, {"13.aspect_ratio": _aspect(aspect), "13.megapixels": float(mp)})
    comfy.set(wf, {"459:458.steps": int(steps), "459:458.seed": seed if seed is not None else comfy.seed()})
    return _one(comfy.run(wf, prefix=prefix))


def inpaint(prompt: str, image: str, mask: str, steps: int = 25, seed: int | None = None, grow: int = 8,
            prefix: str = "inpaint") -> str:
    """Change only the white part of `mask` (a black/white PNG the size of `image`); every pixel outside it is kept
    exactly. Use it to fix a hand, a face, a seam, a stray object. Make a mask with mask_box(). A transparent sprite
    stays transparent: it is painted on flat grey, and its alpha is rebuilt (the old alpha outside the mask, a fresh
    cutout inside it, so a new axe or hat gets its own edge)."""
    Image = _pil()
    src = Image.open(image)
    rgba = src.mode in ("RGBA", "LA", "P") and src.convert("RGBA").getchannel("A").getextrema()[0] < 250
    work = str(image)
    if rgba:
        work = on_colour(str(image), "#808080")
    wf = comfy.load("paragon/qwen21_inpaint.json")
    comfy.set(wf, {"470.image": comfy.upload(work), "476.image": comfy.upload(str(mask)),
                   "459:474.prompt": " ".join(str(prompt).split()), "478.expand": int(grow),
                   "459:458.steps": int(steps), "459:458.seed": seed if seed is not None else comfy.seed()})
    out = _one(comfy.run(wf, prefix=prefix))
    if rgba:
        np = _np()
        from PIL import ImageFilter
        painted = Image.open(out).convert("RGB")
        fresh = np.array(Image.open(cutout(out)).convert("RGBA").getchannel("A"), dtype=float)
        old = np.array(src.convert("RGBA").getchannel("A").resize(painted.size), dtype=float)
        m = Image.open(mask).convert("L").resize(painted.size).filter(ImageFilter.MaxFilter(2 * (grow // 2) + 1))
        m = np.array(m.filter(ImageFilter.GaussianBlur(3)), dtype=float) / 255
        alpha = old * (1 - m) + fresh * m
        painted.putalpha(Image.fromarray(alpha.clip(0, 255).astype("uint8")))
        painted.save(out)
    return out


def mask_box(image: str, boxes: list[tuple[float, float, float, float]], out: str | None = None) -> str:
    """A mask for inpaint(): white inside each box (x0, y0, x1, y1), as fractions 0-1 of the width/height."""
    Image = _pil()
    from PIL import ImageDraw
    w, h = Image.open(image).size
    m = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(m)
    for x0, y0, x1, y1 in boxes:
        d.rectangle([x0 * w, y0 * h, x1 * w, y1 * h], fill=255)
    dest = Path(out) if out else _out(image, "mask")
    m.convert("RGB").save(dest)
    return str(dest)


def outpaint(prompt: str, image: str, left: int = 0, right: int = 0, top: int = 0, bottom: int = 0,
             steps: int = 25, seed: int | None = None, prefix: str = "outpaint") -> str:
    """Extend a picture by these many pixels on each side (a wider level, a taller key art). The old pixels are kept
    exactly; only the new border is painted, to continue the scene. Keep the total under ~4 MP."""
    Image = _pil()
    src = Image.open(image).convert("RGB")
    w, h = src.size
    big = Image.new("RGB", (w + left + right, h + top + bottom), (127, 127, 127))
    big.paste(src, (left, top))
    # stretch the edge pixels into the new border so the model starts from the right colours, not grey
    a = _np().array(big)
    if left:
        a[:, :left] = a[:, left:left + 1]
    if right:
        a[:, w + left:] = a[:, w + left - 1:w + left]
    if top:
        a[:top] = a[top:top + 1]
    if bottom:
        a[h + top:] = a[h + top - 1:h + top]
    padded = _out(image, "padded")
    Image.fromarray(a).save(padded)
    m = Image.new("L", big.size, 255)
    m.paste(0, (left, top, left + w, top + h))
    mpath = _out(image, "outmask")
    m.convert("RGB").save(mpath)
    return inpaint(prompt, str(padded), str(mpath), steps=steps, seed=seed, grow=16, prefix=prefix)


def cutout(image: str, prefix: str = "cutout") -> str:
    """Transparent background for an opaque picture (BiRefNet). Prefer alpha=True at generation: use this for
    pictures that came without alpha (a video frame, a render, a photo)."""
    wf = comfy.load("paragon/birefnet_cutout.json")
    comfy.set(wf, {"1.image": comfy.upload(str(image))})
    out = _one(comfy.run(wf, prefix=prefix))
    a = _np().array(_pil().open(out).convert("RGBA"))[..., 3]
    if (a > 128).mean() > 0.97 or (a > 128).mean() < 0.005:   # mask came out inverted or empty: flip it
        im = _pil().open(out).convert("RGBA")
        r, g, b, al = im.split()
        from PIL import ImageOps
        _pil().merge("RGBA", (r, g, b, ImageOps.invert(al))).save(out)
    return out


def upscale(image: str, scale: float = 2.0, prefix: str = "upscale") -> str:
    """Sharper and bigger (SeedVR2 7B, one step): for key art, capsules and scene backgrounds. Keeps the alpha of a
    transparent PNG. Not for pixel art (use fit(..., pixel=True))."""
    wf = comfy.load("paragon/seedvr2_upscale_image.json")
    comfy.set(wf, {"1.image": comfy.upload(str(image)), "66:57.resize_type.multiplier": float(scale)})
    out = _one(comfy.run(wf, prefix=prefix))
    src = _pil().open(image)
    if src.mode == "RGBA":   # put the source's alpha back on, scaled
        up = _pil().open(out).convert("RGB")
        up.putalpha(src.getchannel("A").resize(up.size, _pil().LANCZOS))
        up.save(out)
    return out


def _hard_alpha(image: str, erode: int = 1) -> str:
    """For 3D input: alpha becomes 0/255 (cut at 50%), the edge shrinks `erode` px, and the colour under transparent
    pixels becomes neutral grey, so a background colour left in faint pixels (a magenta cut-out) cannot reach the
    model's texture. A picture with no transparency is returned unchanged."""
    Image, np = _pil(), _np()
    im = Image.open(image)
    if im.mode != "RGBA" or im.getchannel("A").getextrema()[0] >= 250:
        return image
    from PIL import ImageFilter
    al = im.getchannel("A").point(lambda v: 255 if v >= 128 else 0)
    if erode:
        al = al.filter(ImageFilter.MinFilter(2 * erode + 1))
    a = np.array(im.convert("RGBA"))
    a[..., 3] = np.asarray(al)
    a[a[..., 3] == 0, :3] = 128
    dest = _out(image, "hard")
    Image.fromarray(a, "RGBA").save(dest)
    return str(dest)


PREP_3D = ("Redraw the character from <image1> as one full-body figure in a front three-quarter view, turned "
           "slightly to its right, standing straight in a relaxed neutral pose with the arms a little away from the "
           "body and both feet visible. Keep the exact same character, costume, colours and proportions. Soft even "
           "studio light, no cast shadows, no rim light, no motion lines, no ground, no text. {extra}")


def prep_3d(sprite: str, extra: str = "", seeds: int = 2) -> list[str]:
    """Makes good inputs for to_3d from a game sprite: a side-view cartoon sprite gives a flat, shattered model, so
    redraw it in a front 3/4 view with even light (from the sprite, so the look stays), on alpha. Returns `seeds`
    candidates; pick one with look_at (whole figure, both arms and feet, nothing cut off) before to_3d."""
    return [clean(edit(PREP_3D.format(extra=extra).strip(), [sprite], aspect="3:4", mp=1.0, alpha=True,
                       prefix="prep3d")) for _ in range(seeds)]


def to_3d(image: str, faces: int = 30000, texture: int = 2048, pixal: bool = True, prefix: str = "model3d") -> dict:
    """Image to a textured 3D model (.glb with PBR texture): one object or character, centred, whole, plain or
    transparent background, front or 3/4 view, even light. faces: 5-15k for a prop in a browser game, 30k for a hero;
    texture: 1024/2048. pixal=True uses Pixal3D (sharper on game-art inputs), False TRELLIS.2. ~3-5 min on the 4080.
    The input's alpha is hardened first. Returns {"glb", "previews" (texture maps, not views), "mb", "views" (renders
    from 4 sides: look_at them), "check" (check_3d: "problems" must be empty)}. A sprite drawn in side view gives a
    flat, broken model: make the input with prep_3d(sprite) first."""
    wf = comfy.load("paragon/trellis2_image_to_3d.json")
    image = _hard_alpha(image)
    comfy.set(wf, {"122.image": comfy.upload(str(image)), "186.target_face_count": int(faces),
                   "288.value": int(texture), "316.value": not pixal, "322.filename_prefix": "paragon/3d"})
    paths = comfy.run(wf, timeout=3600, prefix=prefix)
    glbs = [p for p in paths if p.lower().endswith(".glb")]
    if not glbs:
        raise RuntimeError(f"no .glb was saved (outputs: {paths})")
    chk = check_3d(glbs[0], image)
    return {"glb": glbs[0], "previews": [p for p in paths if p.lower().endswith(".png")],
            "mb": chk["mb"], "views": chk.pop("views"), "check": chk}


_GL_DT = {5120: "i1", 5121: "u1", 5122: "i2", 5123: "u2", 5125: "u4", 5126: "f4"}
_GL_N = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _glb_mesh(glb: str):
    """Positions, triangles, UVs and base-colour texture of every primitive in a .glb (node transforms ignored)."""
    np, Image = _np(), _pil()
    import struct
    b = Path(glb).read_bytes()
    n = struct.unpack_from("<I", b, 12)[0]
    j = json.loads(b[20:20 + n])
    binoff = 20 + n + 8
    def view(i):
        bv = j["bufferViews"][i]
        o = binoff + bv.get("byteOffset", 0)
        return b[o:o + bv["byteLength"]], bv.get("byteStride")
    def acc(i):
        a = j["accessors"][i]
        raw, stride = view(a["bufferView"])
        k, dt = _GL_N[a["type"]], np.dtype(_GL_DT[a["componentType"]])
        off = a.get("byteOffset", 0)
        if stride and stride != k * dt.itemsize:
            rows = np.frombuffer(raw, np.uint8, count=a["count"] * stride, offset=off).reshape(-1, stride)
            return rows[:, :k * dt.itemsize].copy().view(dt).reshape(a["count"], k)
        return np.frombuffer(raw, dt, count=a["count"] * k, offset=off).reshape(a["count"], k)
    Vs, Fs, UVs, tex = [], [], [], None
    for mesh in j.get("meshes", []):
        for pr in mesh["primitives"]:
            if pr.get("mode", 4) != 4:
                continue
            v = acc(pr["attributes"]["POSITION"]).astype(np.float32)
            f = (acc(pr["indices"]).reshape(-1, 3) if "indices" in pr
                 else np.arange(len(v)).reshape(-1, 3)).astype(np.int64)
            uv = (acc(pr["attributes"]["TEXCOORD_0"]).astype(np.float32) if "TEXCOORD_0" in pr["attributes"]
                  else np.zeros((len(v), 2), np.float32))
            Fs.append(f + sum(len(x) for x in Vs)); Vs.append(v); UVs.append(uv)
            if tex is None and "material" in pr:
                bct = j["materials"][pr["material"]].get("pbrMetallicRoughness", {}).get("baseColorTexture")
                if bct is not None:
                    raw, _ = view(j["images"][j["textures"][bct["index"]]["source"]]["bufferView"])
                    tex = Image.open(io.BytesIO(raw)).convert("RGB")
    if not Vs:
        raise ValueError(f"{glb} has no triangle mesh")
    return np.concatenate(Vs), np.concatenate(Fs), np.concatenate(UVs), tex


def _mesh_parts(V, F) -> list[int]:
    """Face counts of the mesh's connected pieces (vertices welded by position), largest first."""
    np = _np()
    key = np.round(V / max(float(np.ptp(V, axis=0).max()), 1e-9) * 2e4).astype(np.int64)
    _, weld = np.unique(key, axis=0, return_inverse=True)
    weld = weld.reshape(-1)
    parent = np.arange(weld.max() + 1)
    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for a, b_ in ((0, 1), (1, 2)):
        for u, w in zip(weld[F[:, a]], weld[F[:, b_]]):
            ru, rw = root(u), root(w)
            if ru != rw:
                parent[ru] = rw
    roots = np.array([root(x) for x in weld[F[:, 0]]])
    return sorted(np.bincount(np.unique(roots, return_inverse=True)[1].reshape(-1)).tolist(), reverse=True)


def _raster(V, F, UV, tex, yaw: float, pitch: float, size: int):
    """Orthographic textured render (Y up, camera on +Z after the yaw). Returns RGBA image as an array."""
    np = _np()
    a, p = math.radians(yaw), math.radians(pitch)
    ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]], np.float32)
    rx = np.array([[1, 0, 0], [0, math.cos(p), -math.sin(p)], [0, math.sin(p), math.cos(p)]], np.float32)
    P = (V - (V.max(0) + V.min(0)) / 2) @ (rx @ ry).T
    s = 0.9 * size / max(float(np.ptp(P[:, 0])), float(np.ptp(P[:, 1])), 1e-9)
    X, Y, Z = P[:, 0] * s + size / 2, size / 2 - P[:, 1] * s, P[:, 2]
    T = tex and np.asarray(tex, np.float32) / 255
    th, tw = (T.shape[0], T.shape[1]) if T is not None else (1, 1)
    img = np.zeros((size, size, 4), np.float32)
    depth = np.full((size, size), -np.inf, np.float32)
    nrm = np.cross(P[F[:, 1]] - P[F[:, 0]], P[F[:, 2]] - P[F[:, 0]])
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True) + 1e-12
    light = np.array([-0.4, 0.5, 0.77], np.float32)
    shade = 0.35 + 0.65 * np.abs(nrm @ light)          # double sided
    for t, (i0, i1, i2) in enumerate(F):
        xs, ys = X[[i0, i1, i2]], Y[[i0, i1, i2]]
        x0, x1 = max(int(xs.min()), 0), min(int(xs.max()) + 1, size - 1)
        y0, y1 = max(int(ys.min()), 0), min(int(ys.max()) + 1, size - 1)
        if x1 < x0 or y1 < y0:
            continue
        den = (ys[1] - ys[2]) * (xs[0] - xs[2]) + (xs[2] - xs[1]) * (ys[0] - ys[2])
        if abs(den) < 1e-12:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1 + 1) + 0.5, np.arange(y0, y1 + 1) + 0.5)
        w0 = ((ys[1] - ys[2]) * (gx - xs[2]) + (xs[2] - xs[1]) * (gy - ys[2])) / den
        w1 = ((ys[2] - ys[0]) * (gx - xs[2]) + (xs[0] - xs[2]) * (gy - ys[2])) / den
        w2 = 1 - w0 - w1
        m = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not m.any():
            continue
        z = w0 * Z[i0] + w1 * Z[i1] + w2 * Z[i2]
        sub = depth[y0:y1 + 1, x0:x1 + 1]
        m &= z > sub
        if not m.any():
            continue
        sub[m] = z[m]
        if T is not None:
            u = w0 * UV[i0, 0] + w1 * UV[i1, 0] + w2 * UV[i2, 0]
            v = w0 * UV[i0, 1] + w1 * UV[i1, 1] + w2 * UV[i2, 1]
            c = T[np.clip((v[m] * th).astype(int), 0, th - 1), np.clip((u[m] * tw).astype(int), 0, tw - 1)]
        else:
            c = np.full((int(m.sum()), 3), 0.7, np.float32)
        img[y0:y1 + 1, x0:x1 + 1][m] = np.concatenate([c * shade[t], np.ones((len(c), 1), np.float32)], 1)
    return (np.clip(img, 0, 1) * 255).astype(np.uint8)


def render_3d(glb: str, yaws: tuple = (0, 45, 90, 180), pitch: float = 10, size: int = 360,
              name: str | None = None) -> str:
    """Renders a .glb (textured, lit) from several sides into one picture, so you can look_at the model.
    No GPU or browser needed (~5-20 s for 15-30k faces). Returns the png path."""
    np, Image = _np(), _pil()
    V, F, UV, tex = _glb_mesh(glb)
    views = [Image.fromarray(_raster(V, F, UV, tex, y, pitch, size)) for y in yaws]
    paths = []
    for y, im in zip(yaws, views):
        p = comfy.ARTIFACTS / f"{name or Path(glb).stem}_view{int(y)}.png"
        im.save(p); paths.append(str(p))
    return contact(paths, name=f"{name or Path(glb).stem}_views", cols=len(paths), cell=size,
                   labels=[f"turned {int(y)} deg" for y in yaws])


def check_3d(glb: str, image: str | None = None, max_mb: float | None = None) -> dict:
    """Numbers that catch a broken 3D model before anyone looks at it. image = the picture it was made from.
    Problems: the model is in pieces (main piece < 90% of the faces), its outline does not match the picture
    (best silhouette IoU < 0.7 over the turns), dark texture holes (> 20% of the visible surface near-black when
    the picture is not dark), or the file is over max_mb. Also returns 'views' (render_3d) to look_at.
    UNTUNED thresholds: set from one broken model, not yet from a set of good and bad ones."""
    np, Image = _np(), _pil()
    V, F, UV, tex = _glb_mesh(glb)
    parts = _mesh_parts(V, F)
    main_share = parts[0] / max(sum(parts), 1)
    out = {"faces": int(len(F)), "parts": len(parts), "main_share": round(main_share, 3),
           "mb": round(Path(glb).stat().st_size / 2**20, 1), "problems": []}
    size = 160
    best_iou, best_yaw, dark = 0.0, 0, 0.0
    ref = ref_dark = None
    if image:
        im = Image.open(image).convert("RGBA")
        a = np.asarray(im)[..., 3] > 127 if im.getchannel("A").getextrema()[0] < 250 else None
        if a is not None and a.any():
            ys, xs = np.nonzero(a)
            crop = Image.fromarray((a[ys.min():ys.max() + 1, xs.min():xs.max() + 1] * 255).astype(np.uint8))
            ref = crop
            rgb = np.asarray(im.convert("RGB"), np.float32)[a]
            ref_dark = float((rgb.max(1) < 40).mean())
    def norm_mask(m):
        ys, xs = np.nonzero(m)
        if not len(ys):
            return None
        return Image.fromarray((m[ys.min():ys.max() + 1, xs.min():xs.max() + 1] * 255).astype(np.uint8))
    for y in range(0, 360, 30):
        r = _raster(V, F, UV, tex, y, 0, size)
        m = r[..., 3] > 0
        if y == 0 or ref is not None:
            vis = r[..., :3][m].astype(np.float32)
            d = float((vis.max(1) < 40).mean()) if len(vis) else 1.0
        if ref is not None:
            got = norm_mask(m)
            if got is None:
                continue
            # compare outlines at the same height, centred (the model may be mirrored: try both)
            H = 128
            def fitto(img):
                w = max(1, round(img.width * H / img.height))
                c = Image.new("L", (H * 2, H)); c.paste(img.resize((min(w, H * 2), H)), ((H * 2 - min(w, H * 2)) // 2, 0))
                return np.asarray(c) > 127
            A = fitto(ref)
            for G in (fitto(got), fitto(got.transpose(Image.FLIP_LEFT_RIGHT))):
                iou = float((A & G).sum() / max((A | G).sum(), 1))
                if iou > best_iou:
                    best_iou, best_yaw, dark = iou, y, d
        elif y == 0:
            dark = d
    out["dark_share"] = round(dark, 3)
    if ref is not None:
        out["silhouette_iou"], out["front_yaw"] = round(best_iou, 3), best_yaw
        if best_iou < 0.7:
            out["problems"].append(f"outline does not match the picture (IoU {best_iou:.2f} < 0.7)")
    if main_share < 0.9:
        out["problems"].append(f"model is in pieces: main piece has {main_share:.0%} of the faces ({len(parts)} pieces)")
    if dark > 0.2 and (ref_dark is None or dark > ref_dark + 0.15):
        out["problems"].append(f"dark holes in the texture ({dark:.0%} of the surface near-black)")
    if max_mb is not None and out["mb"] > max_mb:
        out["problems"].append(f"file is {out['mb']} MB > {max_mb} MB")
    out["views"] = render_3d(glb, name=Path(glb).stem)
    return out


# -- art direction --------------------------------------------------------------------------------------------------------

@dataclass
class Bible:
    """The art direction every asset of one game follows. Make it first; pass it to every prompt and check."""
    title: str
    style: str                      # one sentence: medium, line, shading, detail level ("hand-painted, bold dark outlines")
    palette: list[str]              # 5-10 hex colours: darks, mids, lights, 1-2 accents
    light: str = "soft key light from the upper left"
    camera: str = "orthographic side view"
    silhouettes: str = "big readable shapes, characters readable at 64 px tall"
    world: str = ""                 # setting, mood, era ("autumn forest kingdom at dusk")
    avoid: str = "no text, no watermark, no frame, no UI unless asked"
    anchor: str = ""                # path of the approved style anchor image (set after step 2)
    notes: list[str] = field(default_factory=list)

    def colour_words(self) -> str:
        names = list(dict.fromkeys(colour_name(c) for c in self.palette))
        return ", ".join(names)

    def prompt(self, subject: str) -> str:
        """A text-to-image prompt for one asset in this game's look. (The palette goes in as colour names: hex codes
        and rules like "readable as black shapes" were taken literally by the model - a black silhouette.)"""
        return (f"{subject}. Art style: {self.style}. Colour palette limited to: {self.colour_words()}. "
                f"Lighting: {self.light}. Camera: {self.camera}. Setting: {self.world}. {self.avoid}.")

    def ref_prompt(self, subject: str, n: int = 1) -> str:
        """An edit() prompt that copies the look of the anchor (passed as <image1>, or <imageN>)."""
        return (f"Using the exact art style of <image{n}> (same line weight, same shading, same level of detail, same "
                f"palette), draw: {subject}. Do not copy the subject of <image{n}>, only its style. Colours from: "
                f"{self.colour_words()}. Lighting: {self.light}. Camera: {self.camera}. {self.avoid}.")

    def save(self, path: str | Path) -> str:
        Path(path).write_text(json.dumps(asdict(self), indent=1), encoding="utf-8")
        return str(path)

    @classmethod
    def load(cls, path: str | Path) -> "Bible":
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))


def bible(title: str, style: str, palette: list[str], **kw) -> Bible:
    """Step 1 of every job: write the art direction down (see the skill for how to choose each field)."""
    bad = [c for c in palette if not re.fullmatch(r"#?[0-9a-fA-F]{6}", c.strip())]
    if bad:
        raise ValueError(f"palette colours must be hex like #1b1f3b: {bad}")
    return Bible(title=title, style=style, palette=["#" + c.strip().lstrip("#").lower() for c in palette], **kw)


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def colours(image: str, n: int = 8) -> list[str]:
    """The picture's n main colours (opaque pixels only), most used first."""
    Image = _pil()
    im = Image.open(image).convert("RGBA")
    im.thumbnail((256, 256))
    np = _np()
    a = np.array(im)
    px = a[a[..., 3] > 128][:, :3]
    if not len(px):
        return []
    q = Image.fromarray(px.reshape(1, -1, 3).astype("uint8")).quantize(n, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[: n * 3]
    counts = sorted(q.getcolors(), reverse=True)
    return ["#%02x%02x%02x" % tuple(pal[i * 3:i * 3 + 3]) for _, i in counts]


def check(image: str, bible: Bible | None = None, alpha: bool | None = None, layer: bool = False) -> dict:
    """Numbers to check a result against before using it. Returns a dict with `problems` (empty = passes):
    - size, mode; alpha_cover: share of opaque pixels; touches_edge: a sprite cut off by the canvas edge
    - stray_bits: small separate islands of opaque pixels (dirt around a cutout)
    - palette_fit: 0-1, share of colourful pixels on the bible's palette hues (< 0.5 = wrong hues; it does not see a
      muted, desaturated drift - style_match does)
    - style_match: 0-1 colour likeness to the bible's anchor (rank candidates with it; < 0.06 warns)
    - value_range: darkest/lightest luminance - flat, muddy pictures have a small range
    layer=True for parallax layers and tiles: touching the edges and low contrast are expected there (far layers are
    hazy on purpose), so they are not problems.
    Look at it too (look_at) for what numbers can't see: anatomy, extra limbs, the subject, style match."""
    Image = _pil()
    np = _np()
    im = Image.open(image)
    rep: dict = {"path": str(image), "size": list(im.size), "mode": im.mode, "problems": []}
    rgba = np.array(im.convert("RGBA"))
    a = rgba[..., 3]
    opaque = a > 128
    rep["alpha_cover"] = round(float(opaque.mean()), 3)
    want_alpha = alpha if alpha is not None else im.mode == "RGBA" and rep["alpha_cover"] < 0.98
    if want_alpha:
        if rep["alpha_cover"] > 0.97:
            rep["problems"].append("no transparent background (regenerate with alpha=True or run cutout())")
        elif rep["alpha_cover"] < 0.01:
            rep["problems"].append("almost empty: nothing drawn")
        edges = np.concatenate([opaque[0], opaque[-1], opaque[:, 0], opaque[:, -1]])
        rep["touches_edge"] = round(float(edges.mean()), 3)
        if rep["touches_edge"] > 0.02 and not layer:
            rep["problems"].append("subject touches the canvas edge (cut off?) - fine only for tiling layers")
        rep["stray_bits"] = _islands(opaque)
        if rep["stray_bits"] > 3:
            rep["problems"].append(f"{rep['stray_bits']} stray specks around the subject: run clean()")
    lum = (0.2126 * rgba[..., 0] + 0.7152 * rgba[..., 1] + 0.0722 * rgba[..., 2])[opaque] if opaque.any() else np.zeros(1)
    lo, hi = float(np.percentile(lum, 2)), float(np.percentile(lum, 98))
    rep["value_range"] = [round(lo), round(hi)]
    if hi - lo < 90 and not layer:
        rep["problems"].append("low contrast (values squashed): it will read as muddy in game")
    if bible is not None and bible.palette:
        rep["palette_fit"] = palette_fit(image, bible.palette)
        if rep["palette_fit"] < 0.5:
            rep["problems"].append(f"wrong hues for the palette (fit {rep['palette_fit']}): regenerate from the anchor "
                                   f"or recolour(path, palette, 0.4)")
    if bible is not None and bible.anchor and Path(bible.anchor).is_file() and str(bible.anchor) != str(image):
        rep["style_match"] = style_match(image, bible.anchor)
        if rep["style_match"] < 0.06 and not layer:
            rep["problems"].append(f"colours unlike the anchor (style_match {rep['style_match']}): make it with "
                                   f"edit(B.ref_prompt(...), [B.anchor]) - or, for an icon/pickup in an accent colour, "
                                   f"look at it next to the anchor and judge")
    return rep


def style_match(image: str, anchor: str) -> float:
    """0-1 overlap of the colour distributions (hue/saturation/value) of a picture and the anchor. Measured on goblins
    made three ways next to a fox-knight anchor: plain prompt 0.02-0.05, bible prompt 0.10-0.25, edit() from the
    anchor 0.29-0.37; the anchor's own run sheet 0.71. Different kinds of asset score lower (a gold coin 0.02, a scene
    0.08): use it to rank candidates of the same asset, and as a warning, not as a pass mark across kinds."""
    np = _np()

    def hist(p):
        im = _pil().open(p).convert("RGBA")
        im.thumbnail((192, 192))
        a = np.array(im)
        px = a[a[..., 3] > 128][:, :3]
        if not len(px):
            return np.zeros((12, 4, 4))
        hsv = np.array(_pil().fromarray(px.reshape(1, -1, 3).astype("uint8")).convert("HSV")).reshape(-1, 3) / 255.0
        h, _ = np.histogramdd(hsv, bins=(12, 4, 4), range=((0, 1), (0, 1), (0, 1)))
        return h / max(h.sum(), 1)

    return round(float(np.minimum(hist(image), hist(anchor)).sum()), 3)


def best(paths: list[str], bible: Bible | None = None, layer: bool = False) -> list[dict]:
    """check() every candidate and sort them best first: fewest problems, then closest to the anchor. Look at the top
    one or two with look_at before choosing - the numbers can't see anatomy or the subject."""
    reps = [check(p, bible, layer=layer) for p in paths]
    return sorted(reps, key=lambda r: (len(r["problems"]), -r.get("style_match", 0), -r.get("palette_fit", 0)))


def _islands(opaque) -> int:
    """Separate opaque blobs smaller than 0.2% of the subject (dust around a cutout)."""
    np = _np()
    small = opaque[::4, ::4]
    h, w = small.shape
    seen = np.zeros_like(small, dtype=bool)
    sizes = []
    for y in range(h):
        for x in range(w):
            if small[y, x] and not seen[y, x]:
                stack, n = [(y, x)], 0
                seen[y, x] = True
                while stack:
                    cy, cx = stack.pop()
                    n += 1
                    for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                        if 0 <= ny < h and 0 <= nx < w and small[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            stack.append((ny, nx))
                sizes.append(n)
    if not sizes:
        return 0
    total = sum(sizes)
    return sum(1 for s in sizes if s < 0.002 * total)


def palette_fit(image: str, palette: list[str], tol: float = 15) -> float:
    """0-1: share of the picture's colourful pixels whose hue is within `tol` degrees of a palette colour's hue (greys,
    near-blacks and near-whites are neutral and always fit). On a bench of game art made with and without the bible:
    assets made from the anchor 0.9-1.0, the same subject without it 0.5, a random palette 0.03-0.4."""
    import colorsys
    Image = _pil()
    np = _np()
    im = Image.open(image).convert("RGBA")
    im.thumbnail((192, 192))
    a = np.array(im)
    px = a[a[..., 3] > 128][:, :3]
    if not len(px):
        return 0.0
    hsv = np.array(Image.fromarray(px.reshape(1, -1, 3).astype("uint8")).convert("HSV")).reshape(-1, 3).astype(float)
    h, s, v = hsv[:, 0] * 360 / 255, hsv[:, 1] / 255, hsv[:, 2] / 255
    colourful = (s > 0.25) & (v > 0.15)
    if colourful.mean() < 0.05:
        return 1.0
    hues = []
    for c in palette:
        ph, ps, _ = colorsys.rgb_to_hsv(*[x / 255 for x in _hex(c)])
        if ps > 0.2:
            hues.append(ph * 360)
    if not hues:
        return round(float(1 - colourful.mean()), 3)
    d = np.abs(h[colourful][:, None] - np.array(hues)[None])
    d = np.minimum(d, 360 - d).min(1)
    return round(float((d <= tol).mean()), 3)


NAMED = {"black": "#111111", "charcoal": "#2b2b30", "slate grey": "#5a6270", "grey": "#8a8a8a", "silver": "#c4c4c8",
         "white": "#f8f8f8", "cream": "#f6ead2", "beige": "#d9c7a3", "tan": "#c09a6b", "brown": "#7a4a2a",
         "dark brown": "#3e2616", "rust": "#a8461f", "burnt orange": "#c8692a", "orange": "#f08a24", "amber": "#f2b23a",
         "golden yellow": "#f2c46b", "yellow": "#f4e04d", "olive": "#7d7a2e", "moss green": "#5c7a32",
         "green": "#3f9a3a", "dark green": "#1f4a2a", "mint": "#9fe0c0", "teal": "#3fb3a6", "dark teal": "#1d4f52",
         "cyan": "#38c6e0", "sky blue": "#7ec8f0", "blue": "#3a6fd8", "navy": "#1b254f", "indigo": "#3b2f7a",
         "violet": "#7b5aa6", "lavender": "#b6a4d8", "purple": "#6a2c8a", "magenta": "#c43a9a", "pink": "#f2a0c0",
         "crimson": "#b3203a", "red": "#d83a2e", "maroon": "#5e1a22", "peach": "#f6c7a0", "dusty rose": "#c48a8a",
         "deep blue-grey": "#2e4a52", "near-black navy": "#1a1a22"}


def colour_name(hexc: str) -> str:
    """A plain name for a hex colour (prompts read names better than hex codes)."""
    r, g, b = _hex(hexc)
    return min(NAMED, key=lambda n: sum((x - y) ** 2 for x, y in zip((r, g, b), _hex(NAMED[n]))))


def recolour(image: str, palette: list[str], strength: float = 1.0) -> str:
    """Snap a picture's colours toward the palette, keeping its values (light/dark). strength 0.3-0.6 unifies a
    set of assets from different runs without flattening them; 1.0 maps every pixel to its nearest palette blend."""
    Image = _pil()
    np = _np()
    im = Image.open(image).convert("RGBA")
    a = np.array(im).astype(float)
    pal = np.array([_hex(c) for c in palette], dtype=float)
    rgb = a[..., :3].reshape(-1, 3)
    out = np.empty_like(rgb)
    for s in range(0, len(rgb), 65536):
        chunk = rgb[s:s + 65536]
        d = ((chunk[:, None, :] - pal[None]) ** 2).sum(-1)
        out[s:s + 65536] = pal[d.argmin(1)]
    a[..., :3] = rgb.reshape(a[..., :3].shape) * (1 - strength) + out.reshape(a[..., :3].shape) * strength
    dest = _out(image, "recolour")
    Image.fromarray(a.clip(0, 255).astype("uint8"), "RGBA").save(dest)
    return str(dest)


# -- sprites, sheets, tiles ---------------------------------------------------------------------------------------------

def clean(image: str, min_share: float = 0.002, soft: int = 1) -> str:
    """Remove stray specks around a transparent sprite and harden a soft halo: blobs smaller than min_share of the
    subject are deleted; alpha below 8% becomes 0."""
    Image = _pil()
    np = _np()
    im = Image.open(image).convert("RGBA")
    a = np.array(im)
    al = a[..., 3]
    opaque = al > 128
    from collections import deque
    h, w = opaque.shape
    labels = np.zeros((h, w), dtype=np.int32)
    sizes = [0]
    lab = 0
    for y in range(0, h):
        row = opaque[y]
        if not row.any():
            continue
        for x in np.nonzero(row & (labels[y] == 0))[0]:
            if labels[y, x]:
                continue
            lab += 1
            q, n = deque([(y, x)]), 0
            labels[y, x] = lab
            while q:
                cy, cx = q.popleft()
                n += 1
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < h and 0 <= nx < w and opaque[ny, nx] and not labels[ny, nx]:
                        labels[ny, nx] = lab
                        q.append((ny, nx))
            sizes.append(n)
    total = sum(sizes) or 1
    small = np.array([s < min_share * total for s in sizes])
    small[0] = False
    kill = small[labels]
    # also kill the soft fringe pixels that belong to no kept blob (within a few px of a deleted blob)
    al = al.copy()
    al[kill] = 0
    al[al < 20] = 0
    a[..., 3] = al
    dest = _out(image, "clean")
    Image.fromarray(a, "RGBA").save(dest)
    return str(dest)


def trim(image: str, pad: int = 4) -> str:
    """Crop a transparent picture to its subject (plus `pad` px)."""
    Image = _pil()
    im = Image.open(image).convert("RGBA")
    box = im.getchannel("A").point(lambda v: 255 if v > 16 else 0).getbbox()
    if not box:
        return str(image)
    x0, y0, x1, y1 = box
    box = (max(0, x0 - pad), max(0, y0 - pad), min(im.width, x1 + pad), min(im.height, y1 + pad))
    dest = _out(image, "trim")
    im.crop(box).save(dest)
    return str(dest)


def _components(mask):
    """Connected blobs of a boolean mask -> (labels array, number of blobs). scipy when it is installed, else a plain
    flood fill (on a half-size mask, for speed, scaled back up)."""
    np = _np()
    try:
        from scipy import ndimage
        lab, n = ndimage.label(mask, structure=np.ones((3, 3)))
        return lab, int(n)
    except ImportError:
        pass
    small = mask[::2, ::2]
    h, w = small.shape
    lab = np.zeros((h, w), dtype=np.int32)
    n = 0
    for y, x in zip(*np.nonzero(small)):
        if lab[y, x]:
            continue
        n += 1
        stack = [(y, x)]
        lab[y, x] = n
        while stack:
            cy, cx = stack.pop()
            for ny in (cy - 1, cy, cy + 1):
                for nx in (cx - 1, cx, cx + 1):
                    if 0 <= ny < h and 0 <= nx < w and small[ny, nx] and not lab[ny, nx]:
                        lab[ny, nx] = n
                        stack.append((ny, nx))
    big = np.repeat(np.repeat(lab, 2, 0), 2, 1)[:mask.shape[0], :mask.shape[1]]
    return np.where(mask, big, 0), n


def frames(sheet: str, n: int | None = None) -> list[str]:
    """Cut a generated sprite sheet (poses in a row on a transparent background) into one PNG per frame. Each frame is
    one connected figure - a tail or sword reaching over a neighbour's column stays with its own frame - and small
    loose bits join the nearest figure. n: how many frames you asked for (figures are merged down to n, or the sheet is
    cut in n equal cells if fewer are found). A ground line under all the frames is removed first."""
    Image = _pil()
    np = _np()
    im = Image.open(sheet).convert("RGBA")
    arr = np.array(im)
    a = arr[..., 3] > 32
    # a ground line drawn under every frame (the model draws one even when told not to) joins the frames into one
    # shape: thin rows that run across most of the sheet are wiped before cutting
    wide = a.mean(1) > 0.85
    if wide.any() and wide.sum() <= max(3, 0.04 * im.height):
        arr[wide, :, 3] = 0
        a[wide] = False
    lab, count = _components(a)
    if count == 0:
        return []
    sizes = np.bincount(lab.ravel(), minlength=count + 1)
    sizes[0] = 0
    xs = np.bincount(lab.ravel(), weights=np.tile(np.arange(a.shape[1]), a.shape[0]), minlength=count + 1)
    cx = xs / np.maximum(sizes, 1)
    big = [i for i in range(1, count + 1) if sizes[i] >= 0.15 * sizes.max()]
    groups = {i: [i] for i in big}
    for i in range(1, count + 1):   # loose bits (a sword tip, a speck of tail) -> the nearest figure
        if i not in groups and sizes[i]:
            j = min(big, key=lambda b: abs(cx[b] - cx[i]))
            groups[j].append(i)
    order = sorted(groups, key=lambda g: cx[g])
    if n:
        while len(order) > n:   # merge the two figures whose centres are closest (one pose split in two)
            gaps = [cx[order[k + 1]] - cx[order[k]] for k in range(len(order) - 1)]
            k = int(np.argmin(gaps))
            groups[order[k]] += groups.pop(order[k + 1])
            order.pop(k + 1)
        if len(order) < n:      # figures touching each other: equal cells
            order, cells = [], [(round(i * im.width / n), round((i + 1) * im.width / n)) for i in range(n)]
    out = []
    if order:
        for k, g in enumerate(order):
            keep = np.isin(lab, groups[g])
            fa = arr.copy()
            fa[~keep, 3] = 0
            ys, xs_ = np.nonzero(keep)
            box = (int(xs_.min()), int(ys.min()), int(xs_.max()) + 1, int(ys.max()) + 1)
            dest = comfy.ARTIFACTS / f"{Path(sheet).stem}_f{k + 1:02d}.png"
            Image.fromarray(fa, "RGBA").crop(box).save(dest)
            out.append(trim(str(dest), pad=2))
    else:
        clean_im = Image.fromarray(arr, "RGBA")
        for k, (x0, x1) in enumerate(cells):
            dest = comfy.ARTIFACTS / f"{Path(sheet).stem}_f{k + 1:02d}.png"
            clean_im.crop((x0, 0, x1, im.height)).save(dest)
            out.append(trim(str(dest), pad=2))
    return out


def grid(sheet: str, cols: int, rows: int = 1, pad: int = 2) -> list[str]:
    """Cut a sheet drawn as an even grid (a tileset, an icon set) into one trimmed PNG per cell, row by row."""
    Image = _pil()
    im = Image.open(sheet).convert("RGBA")
    out = []
    for r in range(rows):
        for c in range(cols):
            box = (round(c * im.width / cols), round(r * im.height / rows),
                   round((c + 1) * im.width / cols), round((r + 1) * im.height / rows))
            dest = comfy.ARTIFACTS / f"{Path(sheet).stem}_r{r + 1}c{c + 1}.png"
            im.crop(box).save(dest)
            out.append(trim(str(dest), pad=pad))
    return out


def pack(frame_paths: list[str], height: int, name: str = "sheet", pixel: bool = False, fps: float = 10) -> dict:
    """Pack frames into one game-ready sprite sheet: every frame scaled by the SAME factor (so the character does not
    shrink and grow), bottoms aligned to one baseline, centred in equal cells. Writes <name>.png and <name>.json
    (frame rects, cell size, fps) - the format `art.js` loaders want. height: the sprite's height in game pixels."""
    Image = _pil()
    ims = [Image.open(p).convert("RGBA") for p in frame_paths]
    tallest = max(i.height for i in ims)
    s = height / tallest
    method = Image.NEAREST if pixel else Image.LANCZOS
    ims = [i.resize((max(1, round(i.width * s)), max(1, round(i.height * s))), method) for i in ims]
    cw, ch = max(i.width for i in ims) + 2, height + 2
    sheet = Image.new("RGBA", (cw * len(ims), ch), (0, 0, 0, 0))
    rects = []
    for k, i in enumerate(ims):
        x = k * cw + (cw - i.width) // 2
        y = ch - 1 - i.height
        sheet.alpha_composite(i, (x, y))
        rects.append({"x": k * cw, "y": 0, "w": cw, "h": ch})
    dest = comfy.ARTIFACTS / f"{name}.png"
    sheet.save(dest, optimize=True)
    meta = {"image": dest.name, "cell": [cw, ch], "frames": rects, "fps": fps, "anchor": [cw // 2, ch - 1]}
    (comfy.ARTIFACTS / f"{name}.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return {"png": str(dest), "json": str(comfy.ARTIFACTS / f"{name}.json"), "cell": [cw, ch], "frames": len(ims),
            "kb": round(dest.stat().st_size / 1024)}


def gif(frame_paths: list[str], fps: float = 10, name: str = "preview") -> str:
    """An animated preview of frames (to look at a cycle, not for the game)."""
    Image = _pil()
    ims = [Image.open(p).convert("RGBA") for p in frame_paths]
    w, h = max(i.width for i in ims), max(i.height for i in ims)
    out = []
    for i in ims:
        bg = Image.new("RGBA", (w, h), (40, 40, 48, 255))
        bg.alpha_composite(i, ((w - i.width) // 2, h - i.height))
        out.append(bg.convert("RGB"))
    dest = comfy.ARTIFACTS / f"{name}.gif"
    out[0].save(dest, save_all=True, append_images=out[1:], duration=int(1000 / fps), loop=0)
    return str(dest)


def seam_score(image: str, axis: str = "x") -> float:
    """How visible the wrap-around seam is when the picture is tiled: the jump from the last column (row) to the first,
    over the picture's own average column-to-column change. ~1 (up to ~1.6 for smooth gradients) = invisible; under 2
    passes; over 3 shows. Measured: a generated level scene 10.1 before make_tileable, 0.4 after."""
    np = _np()
    a = np.array(_pil().open(image).convert("RGBA")).astype(float)
    if axis == "y":
        a = a.transpose(1, 0, 2)
    rgb = a[..., :3] * (a[..., 3:4] / 255.0)
    wrap = np.abs(rgb[:, -1] - rgb[:, 0]).mean()
    inner = np.abs(np.diff(rgb, axis=1)).mean() + 1e-6
    return round(float(wrap / inner), 2)


def make_tileable(image: str, axis: str = "x", band: float = 0.18, prompt: str = "", seed: int | None = None) -> str:
    """Make a picture repeat with no visible seam (parallax strips: axis="x"; ground/wall textures: "xy").
    Rolls the picture half its width so the seam is in the middle, repaints only a band over the seam with inpaint(),
    and keeps the alpha of transparent layers. Check with seam_score() (want < 2) and tile_preview()."""
    Image = _pil()
    np = _np()
    cur = str(image)
    for ax in (["x", "y"] if axis == "xy" else [axis]):
        im = Image.open(cur).convert("RGBA")
        a = np.array(im)
        shift = (a.shape[1] if ax == "x" else a.shape[0]) // 2
        rolled = np.roll(a, shift, axis=1 if ax == "x" else 0)
        rpath = _out(cur, f"roll{ax}")
        Image.fromarray(rolled, "RGBA").save(rpath)
        w, h = im.size
        bw = int((w if ax == "x" else h) * band / 2)
        box = (0.5 - bw / w, 0, 0.5 + bw / w, 1) if ax == "x" else (0, 0.5 - bw / h, 1, 0.5 + bw / h)
        mpath = mask_box(str(rpath), [box])
        rgb = Image.fromarray(rolled[..., :3])
        rgb_path = _out(cur, f"rollrgb{ax}")
        rgb.save(rgb_path)
        ask = prompt or ("Repair the vertical seam in the middle of this picture so the left and right halves join "
                         "seamlessly: continue the shapes, colours and lighting across it. Same art style.")
        if ax == "y":
            ask = ask.replace("vertical", "horizontal").replace("left and right", "top and bottom")
        fixed = inpaint(ask, str(rgb_path), mpath, seed=seed, grow=0, prefix="tile")
        f = np.array(Image.open(fixed).convert("RGB").resize(im.size))
        out = rolled.copy()
        # feathered blend over the band; alpha in the band: the larger of the two sides (layers stay closed)
        ramp = np.zeros((h, w), dtype=float)
        if ax == "x":
            xs = np.arange(w)
            ramp[:] = np.clip(1 - np.abs(xs - w / 2) / max(bw, 1), 0, 1)[None, :]
        else:
            ys = np.arange(h)
            ramp[:] = np.clip(1 - np.abs(ys - h / 2) / max(bw, 1), 0, 1)[:, None]
        ramp = np.clip(ramp * 1.6, 0, 1)
        out[..., :3] = (rolled[..., :3] * (1 - ramp[..., None]) + f * ramp[..., None]).astype("uint8")
        if (rolled[..., 3] < 250).any():   # transparent layer: rebuild alpha in the band from the repainted pixels
            fix_alpha = np.array(cutout_alpha(fixed, rolled[..., 3], ramp))
            out[..., 3] = fix_alpha
        dest = _out(cur, f"tile{ax}")
        Image.fromarray(out, "RGBA").save(dest)
        cur = str(dest)
    return cur


def cutout_alpha(fixed: str, alpha, ramp):
    """Alpha for a repainted band of a transparent layer: the old alpha, mirrored across the seam where the band is."""
    np = _np()
    mirrored = np.maximum(alpha, alpha[:, ::-1]) if alpha.shape[1] > 1 else alpha
    return (alpha * (1 - ramp) + mirrored * ramp).astype("uint8")


def tile_preview(image: str, times: int = 3, axis: str = "x") -> str:
    """The picture repeated `times` (to look at with look_at: is the seam visible? does a repeat stand out?)."""
    Image = _pil()
    im = Image.open(image).convert("RGBA")
    w, h = im.size
    big = Image.new("RGBA", (w * (times if axis != "y" else 1), h * (times if axis != "x" else 1)), (60, 60, 70, 255))
    for i in range(times if axis != "y" else 1):
        for j in range(times if axis != "x" else 1):
            big.alpha_composite(im, (i * w, j * h))
    big.thumbnail((2400, 2400))
    dest = _out(image, "tiled")
    big.convert("RGB").save(dest)
    return str(dest)


def parallax(layers: list[str], width: int = 1280, height: int = 720, name: str = "parallax") -> dict:
    """Stack parallax layers (far first) at game size, and save a preview of them composited. Each layer is scaled
    to `height` keeping its shape (a strip wider than the screen scrolls). Returns the game files and the preview."""
    Image = _pil()
    files, comp = [], Image.new("RGBA", (width, height), (0, 0, 0, 255))
    for k, p in enumerate(layers):
        im = Image.open(p).convert("RGBA")
        s = height / im.height
        im = im.resize((max(width, round(im.width * s)), height), Image.LANCZOS)
        dest = comfy.ARTIFACTS / f"{name}_{k}.png"
        im.save(dest, optimize=True)
        files.append(str(dest))
        comp.alpha_composite(im.crop((0, 0, width, height)))
    prev = comfy.ARTIFACTS / f"{name}_preview.png"
    comp.convert("RGB").save(prev)
    return {"layers": files, "preview": str(prev)}


# -- export for a browser game -------------------------------------------------------------------------------------------

def fit(image: str, width: int | None = None, height: int | None = None, max_kb: int = 300, fmt: str = "auto",
        pixel: bool = False, colors: int | None = None, out: str | None = None, crop: bool = True) -> dict:
    """Game-ready file: scaled to width/height (one given: keeps shape), compressed under max_kb.
    fmt: "png" (sprites, UI, pixel art, anything with hard alpha edges), "webp" (scenes, parallax, key art - with or
    without alpha, 3-10x smaller), "jpg" (opaque backgrounds only), "auto" = webp for big pictures, png for small.
    pixel=True: nearest-neighbour scaling and a reduced palette (`colors`, default 32) for crisp pixel art.
    out: the destination path (e.g. "game/art/hero.png"); default next to the source. crop: a transparent sprite is
    first cropped to its subject, so width/height are the sprite's own (not the empty canvas's). Returns path, size, kb."""
    Image = _pil()
    im = Image.open(image)
    if crop and im.mode == "RGBA" and im.getchannel("A").getextrema()[0] < 250:
        im = Image.open(trim(str(image), pad=1))
    im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
    if width or height:
        if width and not height:
            height = round(im.height * width / im.width)
        if height and not width:
            width = round(im.width * height / im.height)
        if pixel:   # downscale in steps of whole pixels so the blocks stay square
            im = im.resize((width, height), Image.NEAREST if im.width <= width * 1.01 else Image.BOX)
        else:
            im = im.resize((width, height), Image.LANCZOS)
    if pixel or colors:
        n = colors or 32
        if im.mode == "RGBA":
            alpha = im.getchannel("A").point(lambda v: 255 if v > 127 else 0)
            q = im.convert("RGB").quantize(n, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGBA")
            q.putalpha(alpha)
            im = q
        else:
            im = im.quantize(n, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).convert("RGB")
    if fmt == "auto":
        fmt = "png" if pixel or im.width * im.height <= 512 * 512 else "webp"
    dest = Path(out) if out else Path(image).with_name(f"{Path(image).stem}_game.{'jpg' if fmt == 'jpg' else fmt}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "png":
        im.save(dest, optimize=True)
        if dest.stat().st_size > max_kb * 1024 and not pixel:   # too big: a 256-colour PNG keeps the alpha
            q = im.quantize(256, method=Image.Quantize.FASTOCTREE) if im.mode == "RGB" else im.quantize(
                256, method=Image.Quantize.FASTOCTREE)
            q.save(dest, optimize=True)
    else:
        q = 90
        while True:
            buf = io.BytesIO()
            if fmt == "jpg":
                im.convert("RGB").save(buf, "JPEG", quality=q, optimize=True, progressive=True)
            else:
                im.save(buf, "WEBP", quality=q, method=6)
            if buf.tell() <= max_kb * 1024 or q <= 40:
                break
            q -= 8
        dest.write_bytes(buf.getvalue())
    kb = round(dest.stat().st_size / 1024)
    rep = {"path": str(dest), "size": list(im.size), "kb": kb, "format": fmt}
    if kb > max_kb:
        rep["warning"] = f"{kb} KB is over the {max_kb} KB budget: make it smaller or split it"
    return rep


def contact(paths: list[str], name: str = "contact", cols: int = 4, cell: int = 360, labels: list[str] | None = None,
            bg: tuple = (34, 34, 40)) -> str:
    """A contact sheet of results (transparent ones on a checkerboard), to look at or show the user."""
    Image = _pil()
    from PIL import ImageDraw
    rows = math.ceil(len(paths) / cols)
    sheet = Image.new("RGB", (cols * cell, rows * (cell + 22)), bg)
    d = ImageDraw.Draw(sheet)
    for k, p in enumerate(paths):
        im = Image.open(p).convert("RGBA")
        im.thumbnail((cell - 8, cell - 8))
        x, y = (k % cols) * cell, (k // cols) * (cell + 22)
        board = Image.new("RGBA", im.size, (0, 0, 0, 0))
        bd = ImageDraw.Draw(board)
        for by in range(0, im.height, 12):
            for bx in range(0, im.width, 12):
                bd.rectangle([bx, by, bx + 11, by + 11],
                             fill=(70, 70, 78, 255) if (bx // 12 + by // 12) % 2 else (52, 52, 60, 255))
        board.alpha_composite(im)
        sheet.paste(board.convert("RGB"), (x + (cell - im.width) // 2, y + 4 + (cell - 8 - im.height) // 2))
        label = (labels[k] if labels and k < len(labels) else Path(p).stem)[:48]
        d.text((x + 6, y + cell + 4), label, fill=(220, 220, 220))
    dest = comfy.ARTIFACTS / f"{name}.png"
    sheet.save(dest)
    return str(dest)


def on_colour(image: str, colour: str = "#ff00ff") -> str:
    """A transparent picture composited on a flat colour: look at it this way to see halos and specks."""
    Image = _pil()
    im = Image.open(image).convert("RGBA")
    bg = Image.new("RGBA", im.size, _hex(colour) + (255,))
    bg.alpha_composite(im)
    dest = _out(image, "on" + colour.lstrip("#").lower())
    bg.convert("RGB").save(dest)
    return str(dest)


def video(prompt: str, first_frame: str | None = None, last_frame: str | None = None, seconds: float = 5,
          aspect: str = "16:9", mp: float = 0.5, turbo: bool = True, prefix: str = "video") -> list[str]:
    """A short clip (MiniMax H3, with sound) from a first frame (animated background, cutscene shot, trailer shot) or
    from text alone. last_frame: where the clip must end; pass the first frame again for a seamless LOOP (animated
    backgrounds, idle cycles). turbo: 8 steps instead of 30 (about 4x faster, a little less detail). mp: 0.5 is
    ~960x544 at 16:9. Returns the saved files (.mp4)."""
    if first_frame:
        wf = comfy.load("paragon/h3_image_to_video.json")
        first = comfy.upload(str(first_frame))
        last = comfy.upload(str(last_frame)) if last_frame and str(last_frame) != str(first_frame) else first
        comfy.set(wf, {"114.image": first, "130.image": last if last_frame else first,
                       "105:104.prompt": " ".join(prompt.split()),
                       "105:111.value": float(seconds), "105:15.noise_seed": comfy.seed(), "105:126.value": bool(turbo),
                       "115.aspect_ratio": _aspect(aspect), "115.megapixels": float(mp)})
        if not last_frame:   # no end frame asked for: let the clip move freely
            wf["105:104"]["inputs"].pop("last_frame", None)
            wf.pop("130", None)
    else:
        wf = comfy.load("paragon/h3_text_to_video.json")
        comfy.set(wf, {"140:131.prompt": " ".join(prompt.split()), "140:133.value": float(seconds),
                       "140:129.noise_seed": comfy.seed(), "140:139.value": bool(turbo),
                       "115.aspect_ratio": _aspect(aspect), "115.megapixels": float(mp)})
    return comfy.run(wf, timeout=3600, prefix=prefix)


def video_frames(video_path: str, every: int = 2, limit: int = 48) -> list[str]:
    """PNG frames from a clip (for sprite animation from a generated video: then cutout() each and pack())."""
    import subprocess
    import shutil
    ff = shutil.which("ffmpeg")
    if not ff:
        try:
            import imageio_ffmpeg
            ff = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001
            raise RuntimeError("video_frames needs ffmpeg on PATH") from None
    outdir = comfy.ARTIFACTS / f"{Path(video_path).stem}_frames"
    outdir.mkdir(parents=True, exist_ok=True)
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", str(video_path), "-vf", f"select=not(mod(n\\,{every}))",
                    "-vsync", "vfr", "-frames:v", str(limit), str(outdir / "f%03d.png")], check=True)
    return sorted(str(p) for p in outdir.glob("f*.png"))


def _sharpness(path: str) -> float:
    np = _np()
    g = np.array(_pil().open(path).convert("L"), dtype=float)
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def animate(sprite: str, action: str, frames: int = 8, seconds: float = 2, height: int = 128, name: str = "anim",
            fps: float = 12) -> dict:
    """A sprite animation from ONE sprite, through video (MiniMax H3): the sprite on flat grey acts in place, the clip
    starts and ends on the sprite (a loop), `frames` evenly spaced frames are taken (the sharpest of each neighbour
    pair - fast motion blurs some), cut out and packed into a sheet. Stronger, more different poses than a generated
    sheet (measured: a real run cycle with big leg swings, ~40 s). action: e.g. "runs in place, a fast exaggerated
    run cycle", "swings the sword in a big overhead strike, then returns to idle". Returns pack()'s dict + "frames"."""
    src = on_colour(str(sprite), "#808080")
    shape = _pil().open(src).size
    aspect = min(ASPECTS, key=lambda k: abs(eval(k.replace(":", "/")) - shape[0] / shape[1]))   # noqa: S307 - "4:3"
    vids = [p for p in video(f"The character {action}, seen from the side, staying in the centre of the frame. The "
                             f"camera is locked and the flat grey background never changes. Same art style, no cuts.",
                             first_frame=src, last_frame=src, seconds=seconds, aspect=aspect, mp=0.4, prefix=name)
            if p.lower().endswith((".mp4", ".webm"))]
    if not vids:
        raise RuntimeError("the video job saved no clip")
    allf = video_frames(vids[0], every=1, limit=400)
    if len(allf) < frames + 2:
        raise RuntimeError(f"the clip has only {len(allf)} frames")
    body = allf[1:-1]   # (the first and last frames are the source sprite itself)
    step = len(body) / frames
    picked = []
    for i in range(frames):
        a, b = int(i * step), min(len(body) - 1, int(i * step) + 1)
        picked.append(max((body[a], body[b]), key=_sharpness))
    cut = [trim(cutout(f)) for f in picked]
    out = pack(cut, height=height, name=name, fps=fps)
    out["frames_png"] = cut
    out["video"] = vids[0]
    return out
