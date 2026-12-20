"""comfy.art helpers that need no ComfyUI: slicing, packing, tiling scores, export, checks; and comfy.py's bundled
workflows, its refusal of half-valid workflows and its 3D output pickup. (The live recipes: evals/bench/comfy_game_art.py.)"""
from __future__ import annotations

import json

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")

from jevh.tools import comfy, comfy_art as A  # noqa: E402


@pytest.fixture(autouse=True)
def _artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(comfy, "ARTIFACTS", tmp_path / "art")
    (tmp_path / "art").mkdir()
    return tmp_path


def _sprite_sheet(path, n=6, gap=30, size=(60, 90)):
    w, h = size
    im = Image.new("RGBA", (n * (w + gap) + gap, h + 40), (0, 0, 0, 0))
    for i in range(n):
        x = gap + i * (w + gap)
        body = Image.new("RGBA", (w, h - i * 3), (63, 179, 166, 255))   # frames of different heights
        im.alpha_composite(body, (x, 20 + i * 3))
    im.save(path)
    return str(path)


def test_frames_cuts_by_gaps_and_pack_aligns_feet(tmp_path):
    sheet = _sprite_sheet(tmp_path / "sheet.png")
    fr = A.frames(sheet)
    assert len(fr) == 6
    assert len(A.frames(sheet, n=5)) == 5          # merged down to what was asked for
    pk = A.pack(fr, height=64, name="run")
    meta = json.loads(open(pk["json"], encoding="utf-8").read())
    assert pk["frames"] == 6 and len(meta["frames"]) == 6
    sheet_im = np.array(Image.open(pk["png"]))[..., 3]
    cw, ch = meta["cell"]
    bottoms = [np.nonzero(sheet_im[:, k * cw:(k + 1) * cw].any(1))[0].max() for k in range(6)]
    assert len(set(bottoms)) == 1                   # one baseline for every frame
    assert A.gif(fr).endswith(".gif")


def test_grid_cuts_cells(tmp_path):
    im = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    for c in range(4):
        for r in range(2):
            im.alpha_composite(Image.new("RGBA", (60, 60), (200, 100, 40, 255)), (c * 100 + 20, r * 100 + 20))
    im.save(tmp_path / "tiles.png")
    cells = A.grid(str(tmp_path / "tiles.png"), 4, 2)
    assert len(cells) == 8 and all(Image.open(p).size == (64, 64) for p in cells)


def test_seam_score_sees_a_seam(tmp_path):
    x = np.linspace(0, 1, 512)[None, :, None]
    ramp = (np.repeat(x, 128, 0) * 255).repeat(3, 2).astype("uint8")       # dark at the left, light at the right
    Image.fromarray(ramp).save(tmp_path / "ramp.png")
    wave = (127 + 120 * np.sin(np.linspace(0, 8 * np.pi, 512, endpoint=False)))[None, :, None]
    Image.fromarray(np.repeat(wave, 128, 0).repeat(3, 2).astype("uint8")).save(tmp_path / "wave.png")
    assert A.seam_score(str(tmp_path / "ramp.png")) > 3
    assert A.seam_score(str(tmp_path / "wave.png")) < 2


def test_fit_crops_scales_and_keeps_budget(tmp_path):
    im = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
    im.alpha_composite(Image.new("RGBA", (300, 600), (200, 80, 40, 255)), (100, 200))
    im.save(tmp_path / "s.png")
    r = A.fit(str(tmp_path / "s.png"), height=128, max_kb=60)
    assert r["size"][1] == 128 and r["size"][0] < 128 and r["kb"] <= 60 and r["format"] == "png"
    px = A.fit(str(tmp_path / "s.png"), height=48, pixel=True, colors=8, out=str(tmp_path / "game" / "art" / "p.png"))
    assert px["size"][1] == 48 and (tmp_path / "game" / "art" / "p.png").is_file()
    noise = (np.random.default_rng(0).random((1080, 1920, 3)) * 255).astype("uint8")
    Image.fromarray(noise).save(tmp_path / "scene.png")
    big = A.fit(str(tmp_path / "scene.png"), height=540, max_kb=400)
    assert big["format"] == "webp" and big["size"] == [960, 540]


def test_check_flags_the_usual_problems(tmp_path):
    B = A.bible("t", "flat", ["#1a1a22", "#3fb3a6", "#c8692a", "#f6e7d0"])
    good = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    good.alpha_composite(Image.new("RGBA", (100, 160), (63, 179, 166, 255)), (78, 48))
    good.alpha_composite(Image.new("RGBA", (40, 40), (26, 26, 34, 255)), (108, 60))
    good.alpha_composite(Image.new("RGBA", (30, 30), (246, 231, 208, 255)), (120, 140))
    good.save(tmp_path / "good.png")
    assert A.check(str(tmp_path / "good.png"), B)["problems"] == []
    cut = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    cut.alpha_composite(Image.new("RGBA", (200, 256), (63, 179, 166, 255)), (56, 0))
    cut.save(tmp_path / "cut.png")
    assert any("edge" in p for p in A.check(str(tmp_path / "cut.png"), alpha=True)["problems"])
    assert not any("edge" in p for p in A.check(str(tmp_path / "cut.png"), alpha=True, layer=True)["problems"])
    Image.new("RGBA", (256, 256), (230, 40, 200, 255)).save(tmp_path / "pink.png")
    assert any("hues" in p for p in A.check(str(tmp_path / "pink.png"), B)["problems"])
    dusty = good.copy()
    for i in range(10):
        dusty.alpha_composite(Image.new("RGBA", (4, 4), (63, 179, 166, 255)), (10 + i * 22, 230))
    dusty.save(tmp_path / "dusty.png")
    assert A.check(str(tmp_path / "dusty.png"))["stray_bits"] > 3
    assert A.check(A.clean(str(tmp_path / "dusty.png")))["stray_bits"] == 0


def test_style_match_ranks_like_the_anchor(tmp_path):
    def blob(name, colour):
        im = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
        im.alpha_composite(Image.new("RGBA", (80, 80), colour), (24, 24))
        im.save(tmp_path / name)
        return str(tmp_path / name)
    anchor, near, far = blob("a.png", (63, 179, 166, 255)), blob("n.png", (60, 170, 160, 255)), blob("f.png", (200, 60, 200, 255))
    assert A.style_match(near, anchor) > A.style_match(far, anchor)
    B = A.bible("t", "s", ["#3fb3a6", "#1a1a22"])
    B.anchor = anchor
    assert A.best([far, near], B)[0]["path"] == near


def test_bible_prompt_uses_colour_names_not_hex():
    B = A.bible("t", "hand-painted", ["#1a1a22", "#3fb3a6", "c8692a"], silhouettes="readable as solid black shapes")
    p = B.prompt("a goblin")
    assert "#" not in p and "teal" in p and "black shapes" not in p
    assert "<image1>" in B.ref_prompt("a bat") and "#" not in B.ref_prompt("a bat")
    with pytest.raises(ValueError):
        A.bible("t", "s", ["red"])


def test_bundled_workflows_load_and_list(monkeypatch, tmp_path):
    monkeypatch.setattr(comfy, "WORKFLOWS", tmp_path / "none")
    names = comfy.workflows()
    assert "paragon/qwen21_t2i.json" in names and "paragon/qwen21_inpaint.json" in names
    for n in names:
        wf = comfy.load(n)
        assert all("class_type" in node for node in wf.values())


def test_run_refuses_a_half_valid_workflow(monkeypatch):
    calls = []

    def post(path, body, timeout=60):
        calls.append(path)
        if path == "/prompt":
            return {"prompt_id": "p1", "node_errors": {"56": {"errors": [{"message": "Required input is missing"}]}}}
        return {}
    monkeypatch.setattr(comfy, "_post", post)
    with pytest.raises(RuntimeError, match="rejected nodes"):
        comfy.run({"1": {"class_type": "X", "inputs": {}}})
    assert "/queue" in calls   # (the outputs ComfyUI did accept are taken off the queue again)


def test_3d_results_are_saved(monkeypatch, tmp_path):
    got = []
    monkeypatch.setattr(comfy, "_get", lambda path, raw=False, timeout=30: got.append(path) or b"glb")
    paths = comfy._save_outputs({"322": {"result": ["3d/ComfyUI_00002.glb", {"camera": 1}]},
                                 "323": {"result": ["preview3d_x.glb [temp]", {}]}}, "m")
    assert len(paths) == 1 and paths[0].endswith("m_ComfyUI_00002.glb")
    assert "subfolder=3d" in got[0]


def _glb(path, boxes, colour=(200, 120, 40)):
    """A tiny .glb: one axis-aligned box per (centre, half-size), textured with one flat colour."""
    import io as _io
    import struct
    V, F = [], []
    for (cx, cy, cz), (hx, hy, hz) in boxes:
        o = len(V)
        V += [(cx + sx * hx, cy + sy * hy, cz + sz * hz) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
        for q in ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)):
            F += [(o + q[0], o + q[1], o + q[2]), (o + q[0], o + q[2], o + q[3])]
    v = np.array(V, np.float32); f = np.array(F, np.uint32); uv = np.full((len(V), 2), 0.5, np.float32)
    buf = _io.BytesIO(); Image.new("RGB", (4, 4), colour).save(buf, "PNG"); png = buf.getvalue()
    blobs = [v.tobytes(), f.tobytes(), uv.tobytes(), png]
    views, off = [], 0
    for b in blobs:
        views.append({"buffer": 0, "byteOffset": off, "byteLength": len(b)}); off += (len(b) + 3) // 4 * 4
    binary = b"".join(b + b"\0" * ((-len(b)) % 4) for b in blobs)
    j = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": len(binary)}], "bufferViews": views,
         "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(v), "type": "VEC3"},
                       {"bufferView": 1, "componentType": 5125, "count": f.size, "type": "SCALAR"},
                       {"bufferView": 2, "componentType": 5126, "count": len(v), "type": "VEC2"}],
         "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 2}, "indices": 1, "material": 0}]}],
         "images": [{"bufferView": 3, "mimeType": "image/png"}], "textures": [{"source": 0}],
         "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]}
    js = json.dumps(j).encode(); js += b" " * ((-len(js)) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js + struct.pack("<II", len(binary), 0x004E4942) + binary
    path.write_bytes(struct.pack("<III", 0x46546C67, 2, 12 + len(body)) + body)
    return str(path)


def test_render_and_check_3d(tmp_path):
    whole = _glb(tmp_path / "whole.glb", [((0, 0, 0), (0.2, 0.5, 0.15))])
    pieces = _glb(tmp_path / "pieces.glb", [((0, 0, 0), (0.2, 0.3, 0.15)), ((0.6, 0.6, 0), (0.2, 0.3, 0.15))])
    pic = Image.new("RGBA", (200, 300), (0, 0, 0, 0))
    pic.alpha_composite(Image.new("RGBA", (80, 200), (200, 120, 40, 255)), (60, 50))   # a tall box, like the model
    pic.save(tmp_path / "pic.png")
    views = A.render_3d(whole, yaws=(0, 90), size=96)
    im = np.asarray(Image.open(views).convert("RGB"))
    assert (np.abs(im.astype(int) - (34, 34, 40)).sum(-1) > 60).mean() > 0.05      # the model is drawn
    good = A.check_3d(whole, str(tmp_path / "pic.png"))
    assert good["problems"] == [] and good["parts"] == 1 and good["silhouette_iou"] > 0.8
    bad = A.check_3d(pieces, str(tmp_path / "pic.png"))
    assert bad["parts"] == 2 and any("pieces" in p for p in bad["problems"])
    dark = A.check_3d(_glb(tmp_path / "dark.glb", [((0, 0, 0), (0.2, 0.5, 0.15))], colour=(5, 5, 5)))
    assert any("dark" in p for p in dark["problems"])


def test_hard_alpha_drops_a_faint_background_colour(tmp_path):
    a = np.zeros((40, 40, 4), np.uint8)
    a[..., :3] = (255, 0, 255); a[..., 3] = 30                         # faint magenta all around
    a[10:30, 10:30] = (60, 180, 160, 255)
    Image.fromarray(a, "RGBA").save(tmp_path / "s.png")
    out = np.asarray(Image.open(A._hard_alpha(str(tmp_path / "s.png"))))
    assert set(np.unique(out[..., 3])) <= {0, 255}
    assert not ((out[..., 0] > 200) & (out[..., 2] > 200) & (out[..., 1] < 50)).any()
    assert out[20, 20, 3] == 255 and out[10, 10, 3] == 0              # the edge shrank by one pixel
