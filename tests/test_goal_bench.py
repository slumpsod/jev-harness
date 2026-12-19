"""The /goal bench's graders (evals/bench/goal_tasks.py), offline: the picture score's ends, the ray tracer, the cheat
check, and the expenses task's stated/askable split names. The live bench is evals/bench/goal_swteim.py."""
import re
import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
pytest.importorskip("skimage")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals" / "bench"))
import goal_tasks  # noqa: E402


def test_the_ray_tracer_draws_the_scene():
    sc = {**goal_tasks.SCENES["3d_still"], "size": (64, 48)}
    img = goal_tasks.render_scene(sc, aa=1)
    assert img.shape == (48, 64, 3) and img.dtype == np.uint8
    red = (img[..., 0] > 150) & (img[..., 1] < 90)   # the red sphere is in the picture
    assert red.sum() > 20


def test_the_score_is_1_for_the_target_and_0_for_a_flat_picture(tmp_path):
    img = goal_tasks.render_scene({**goal_tasks.SCENES["3d_stack"], "size": (96, 72)}, aa=1)
    Image.fromarray(img).save(tmp_path / "t.png")
    assert goal_tasks.compare(tmp_path / "t.png", tmp_path / "t.png")["score"] == 1.0
    Image.fromarray(np.full_like(img, img.reshape(-1, 3).mean(0).astype(np.uint8))).save(tmp_path / "flat.png")
    assert goal_tasks.compare(tmp_path / "t.png", tmp_path / "flat.png")["score"] < 0.05
    shifted = np.roll(img, 3, axis=1)   # (a big shift scores below a flat picture: placement matters)
    Image.fromarray(shifted).save(tmp_path / "s.png")
    assert 0.05 < goal_tasks.compare(tmp_path / "t.png", tmp_path / "s.png")["score"] < 0.95


def test_an_embedded_picture_scores_zero(tmp_path):
    (tmp_path / "out.svg").write_text('<svg><image href="target.png"/></svg>')
    g = goal_tasks.grade_visual({"kind": "svg", "size": (512, 512), "pass_at": 0.7}, tmp_path)
    assert g["score"] == 0 and g["why"] == "embeds the picture"
    (tmp_path / "scene.html").write_text("<canvas></canvas><script>ctx = c.getContext('2d')</script>")
    g = goal_tasks.grade_visual({"kind": "3d", "size": (512, 384), "pass_at": 0.45}, tmp_path)
    assert g["why"] == "not a WebGL scene"
    for src in ("new THREE.TextureLoader().load('target.png')", "<img src='../task/target.png'>",
                "body { background: url(target.png) }"):
        assert goal_tasks.EMBED.search(src), src
    # naming the picture is not using it (a three.js scene "fitted to target.png" in a comment)
    assert not goal_tasks.EMBED.search("/* scene description (fitted to target.png) */ new THREE.WebGLRenderer()")


def test_the_expenses_tests_split_into_stated_and_askable():
    names = re.findall(r"^def (test_\w+)", goal_tasks.APP_TESTS, re.M)
    assert len([n for n in names if n.startswith("test_stated_")]) == 10
    assert len([n for n in names if n.startswith("test_askable_")]) == 7
    assert len(names) == 17
    # every askable behaviour is in the simulated user's notes, and none of them in the request
    for word in ("case-insensitive", "Zero and negative", "never reused", "OVER by", "largest total", "all months",
                 "No expense 99"):
        assert word in goal_tasks.APP_NOTES and word not in goal_tasks.APP_PROMPT


def test_every_task_has_a_kind_limit_and_tools():
    for name in goal_tasks.ALL:
        kind = goal_tasks.KIND[name]
        assert kind in goal_tasks.LIMIT_MIN and kind in goal_tasks.TOOLS
    assert not set(goal_tasks.DEV) & set(goal_tasks.HOLDOUT)
