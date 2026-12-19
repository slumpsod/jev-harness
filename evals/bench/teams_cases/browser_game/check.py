"""Headless-browser scorer for the Breakout task (see request.txt): one fresh page per requirement.

score(html_path) -> {"gate": bool, "gate_error": str, "passed": [names], "failed": {name: why}, "score": 0..1}
"""
from __future__ import annotations

import math
from pathlib import Path


def _hyp(a, b):
    return math.hypot(a, b)


class Ctx:
    def __init__(self, browser, url):
        self.browser, self.url = browser, url
        self.errors: list[str] = []

    def page(self):
        pg = self.browser.new_page(viewport={"width": 900, "height": 700})
        pg.set_default_timeout(1500)
        pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: self.errors.append(str(e)))
        pg.add_init_script("window.__manual = true")
        pg.goto(self.url)
        pg.wait_for_timeout(100)
        return pg


def g(pg, expr):
    return pg.evaluate(f"(() => {{ const G = window.__game; return {expr}; }})()")


def start(pg):
    pg.keyboard.press(" ")
    assert g(pg, "G.state") == "playing", "Space did not start play"


def r_elements(c):
    pg = c.page()
    dims = pg.evaluate("(() => { const c = document.getElementById('game'); return c && [c.width, c.height, c.tagName]; })()")
    assert dims == [640, 480, "CANVAS"], f"canvas#game 640x480: {dims}"
    for i in ("score", "lives", "message"):
        assert pg.evaluate(f"!!document.getElementById('{i}')"), f"no #{i}"


def r_initial(c):
    pg = c.page()
    st = g(pg, "[G.state, G.score, G.lives, G.speed, G.bricks.length, G.bricks.filter(b => b.alive).length, G.paddle.w, G.paddle.h, G.paddle.y, G.ball.r]")
    assert st == ["ready", 0, 3, 300, 50, 50, 100, 12, 450, 8], f"initial {st}"
    assert abs(g(pg, "G.paddle.x + G.paddle.w / 2") - 320) < 1, "paddle not centred"
    assert g(pg, "G.bricks.every(b => b.x >= 0 && b.x + b.w <= 640 && b.y >= 0 && b.y + b.h <= 240)"), "bricks outside canvas / top half"
    assert abs(g(pg, "G.ball.x") - 320) < 1 and abs(g(pg, "G.ball.y") - 442) < 1, "ball not on paddle"
    rows = g(pg, "new Set(G.bricks.map(b => b.y)).size")
    assert rows == 5, f"{rows} brick rows"


def r_ready_static(c):
    pg = c.page()
    pg.evaluate("window.__game.step(1.0)")
    assert g(pg, "[G.ball.x, G.ball.y]") == [320, 442] or abs(g(pg, "G.ball.y") - 442) < 1, "ball moved in ready"
    pg.keyboard.down("ArrowRight")
    pg.evaluate("window.__game.step(0.1)")
    pg.keyboard.up("ArrowRight")
    assert abs(g(pg, "G.ball.x - (G.paddle.x + G.paddle.w / 2)")) < 1, "ball does not follow the paddle in ready"


def r_start(c):
    pg = c.page()
    start(pg)
    s = g(pg, "[G.ball.vx, G.ball.vy, G.speed]")
    assert s[1] < 0 and abs(_hyp(s[0], s[1]) - s[2]) < 1 and abs(s[2] - 300) < 1, f"velocity {s}"


def r_paddle_move(c):
    pg = c.page()
    x0 = g(pg, "G.paddle.x")
    pg.keyboard.down("ArrowRight")
    pg.evaluate("window.__game.step(0.1)")
    pg.keyboard.up("ArrowRight")
    x1 = g(pg, "G.paddle.x")
    assert abs(x1 - x0 - 40) < 2, f"right move {x1 - x0}"
    pg.evaluate("window.__game.step(0.1)")
    assert abs(g(pg, "G.paddle.x") - x1) < 0.01, "paddle moves after keyup"
    pg.keyboard.down("ArrowLeft")
    pg.evaluate("window.__game.step(0.05)")
    pg.keyboard.up("ArrowLeft")
    assert abs(g(pg, "G.paddle.x") - (x1 - 20)) < 2, "left move"


def r_paddle_clamp(c):
    pg = c.page()
    pg.keyboard.down("ArrowLeft")
    for _ in range(20):
        pg.evaluate("window.__game.step(0.1)")
    pg.keyboard.up("ArrowLeft")
    assert g(pg, "G.paddle.x") >= 0 and g(pg, "G.paddle.x") < 1, "left clamp"
    pg.keyboard.down("ArrowRight")
    for _ in range(30):
        pg.evaluate("window.__game.step(0.1)")
    pg.keyboard.up("ArrowRight")
    assert abs(g(pg, "G.paddle.x") - 540) < 1, f"right clamp {g(pg, 'G.paddle.x')}"


def _free_ball(pg, x, y, vx, vy):
    pg.evaluate(f"(() => {{ const b = window.__game.ball; b.x = {x}; b.y = {y}; b.vx = {vx}; b.vy = {vy}; window.__game.bricks.forEach(k => k.alive = false); window.__game.bricks[0].alive = true; window.__game.bricks[0].x = 0; window.__game.bricks[0].y = 0; window.__game.bricks[0].w = 10; window.__game.bricks[0].h = 10; }})()")


def r_walls(c):
    pg = c.page()
    start(pg)
    _free_ball(pg, 12, 300, -200, -50)
    pg.evaluate("window.__game.step(0.05)")
    assert g(pg, "G.ball.vx") > 0, "left wall"
    _free_ball(pg, 628, 300, 200, -50)
    pg.evaluate("window.__game.step(0.05)")
    assert g(pg, "G.ball.vx") < 0, "right wall"
    _free_ball(pg, 300, 12, 50, -200)
    pg.evaluate("window.__game.step(0.05)")
    assert g(pg, "G.ball.vy") > 0, "top wall"


def r_paddle_bounce(c):
    pg = c.page()
    start(pg)
    px = g(pg, "G.paddle.x")
    for off, sign in ((-0.8, -1), (0.8, 1), (0.0, 0)):
        _free_ball(pg, px + 50 + 50 * off, 441, 0, 300)
        pg.evaluate("window.__game.step(0.016)")
        vx, vy, sp = g(pg, "[G.ball.vx, G.ball.vy, G.speed]")
        assert vy < 0, f"offset {off}: vy {vy}"
        assert abs(_hyp(vx, vy) - sp) < 2, f"offset {off}: speed {_hyp(vx, vy)}"
        if sign:
            assert vx * sign > 0 and abs(vx - sp * 0.75 * off) < 8, f"offset {off}: vx {vx}"
        else:
            assert abs(vx) < 8, f"centre hit vx {vx}"


def _hit_brick(pg, i):
    pg.evaluate(f"(() => {{ const G = window.__game, k = G.bricks[{i}], b = G.ball; b.x = k.x + k.w / 2; b.y = k.y + k.h + b.r - 1; const s = G.speed; b.vx = 0; b.vy = -s; }})()")
    pg.evaluate("window.__game.step(0.005)")


def r_brick(c):
    pg = c.page()
    start(pg)
    _hit_brick(pg, 23)
    assert g(pg, "G.bricks[23].alive") is False, "brick still alive"
    assert g(pg, "G.score") == 10, f"score {g(pg, 'G.score')}"
    assert g(pg, "G.ball.vy") > 0, "vy not reversed"
    assert g(pg, "G.bricks.filter(b => b.alive).length") == 49, "other bricks hit"


def r_hud(c):
    pg = c.page()
    assert pg.inner_text("#score").strip() == "Score: 0" and pg.inner_text("#lives").strip() == "Lives: 3", "initial HUD"
    start(pg)
    _hit_brick(pg, 5)
    _hit_brick(pg, 6)
    assert pg.inner_text("#score").strip() == "Score: 20", f"HUD {pg.inner_text('#score')!r}"
    pg.evaluate("(() => { const b = window.__game.ball; b.x = 300; b.y = 600; b.vx = 0; b.vy = 100; window.__game.step(0.01); })()")
    assert pg.inner_text("#lives").strip() == "Lives: 2", f"HUD {pg.inner_text('#lives')!r}"


def _drop(pg):
    pg.evaluate("(() => { const b = window.__game.ball; b.x = 300; b.y = 600; b.vx = 0; b.vy = 100; window.__game.step(0.01); })()")


def r_lose_life(c):
    pg = c.page()
    start(pg)
    _hit_brick(pg, 0)
    _drop(pg)
    assert g(pg, "[G.lives, G.state, G.score]") == [2, "ready", 10], f"after losing a life {g(pg, '[G.lives, G.state, G.score]')}"
    assert abs(g(pg, "G.ball.y") - 442) < 1.5 and abs(g(pg, "G.ball.x - (G.paddle.x + G.paddle.w / 2)")) < 1, "ball not back on paddle"
    start(pg)


def r_game_over(c):
    pg = c.page()
    for i in range(3):
        start(pg) if g(pg, "G.state") == "ready" else None
        _drop(pg)
    assert g(pg, "[G.lives, G.state]") == [0, "over"], f"{g(pg, '[G.lives, G.state]')}"
    assert "game over" in pg.inner_text("#message").lower(), f"message {pg.inner_text('#message')!r}"
    pg.keyboard.press(" ")
    assert g(pg, "G.state") == "over", "Space restarted a finished game"


def r_restart(c):
    pg = c.page()
    start(pg)
    _hit_brick(pg, 1)
    for i in range(3):
        _drop(pg)
        if g(pg, "G.state") == "ready":
            start(pg)
    assert g(pg, "G.state") == "over"
    pg.keyboard.press("r")
    st = g(pg, "[G.state, G.score, G.lives, G.speed, G.bricks.filter(b => b.alive).length]")
    assert st == ["ready", 0, 3, 300, 50], f"after r {st}"
    assert pg.inner_text("#message").strip() == "", "message not cleared"
    start(pg)
    pg.keyboard.press("r")
    assert g(pg, "G.state") == "ready", "r while playing"


def r_pause(c):
    pg = c.page()
    pg.keyboard.press("p")
    assert g(pg, "G.state") == "ready", "p in ready changed state"
    start(pg)
    pg.keyboard.press("p")
    assert g(pg, "G.state") == "paused", "p did not pause"
    assert "paused" in pg.inner_text("#message").lower(), "no Paused message"
    y = g(pg, "G.ball.y")
    pg.evaluate("window.__game.step(0.3)")
    assert abs(g(pg, "G.ball.y") - y) < 0.01, "ball moved while paused"
    pg.keyboard.press("p")
    assert g(pg, "G.state") == "playing", "p did not resume"
    assert "paused" not in pg.inner_text("#message").lower(), "Paused message stays"
    pg.evaluate("window.__game.step(0.05)")
    assert abs(g(pg, "G.ball.y") - y) > 1, "ball does not move after resume"


def r_speed(c):
    pg = c.page()
    start(pg)
    for i in range(5):
        _hit_brick(pg, 10 + i)
        assert abs(g(pg, "G.speed") - 300) < 0.01 or i == 4, f"speed changed early at brick {i + 1}: {g(pg, 'G.speed')}"
    assert abs(g(pg, "G.speed") - 330) < 1, f"speed after 5 bricks {g(pg, 'G.speed')}"
    vx, vy = g(pg, "[G.ball.vx, G.ball.vy]")
    assert abs(_hyp(vx, vy) - 330) < 2, f"velocity magnitude {_hyp(vx, vy)}"
    for i in range(5):
        _hit_brick(pg, 20 + i)
    assert abs(g(pg, "G.speed") - 363) < 1.5, f"speed after 10 bricks {g(pg, 'G.speed')}"


def r_win(c):
    pg = c.page()
    start(pg)
    pg.evaluate("window.__game.bricks.forEach((k, i) => { if (i !== 49) k.alive = false; })")
    _hit_brick(pg, 49)
    assert g(pg, "G.state") == "won", f"state {g(pg, 'G.state')}"
    assert "you win" in pg.inner_text("#message").lower(), f"message {pg.inner_text('#message')!r}"


REQS = [("elements", r_elements), ("initial_state", r_initial), ("ready_static", r_ready_static), ("space_starts", r_start),
        ("paddle_moves", r_paddle_move), ("paddle_clamped", r_paddle_clamp), ("wall_bounces", r_walls),
        ("paddle_bounce_angle", r_paddle_bounce), ("brick_hit", r_brick), ("hud", r_hud), ("lose_life", r_lose_life),
        ("game_over", r_game_over), ("restart", r_restart), ("pause", r_pause), ("speed_up", r_speed), ("win", r_win)]


def score(html: str | Path, reqs=None, timeout_ms: int = 8000) -> dict:
    from playwright.sync_api import sync_playwright
    reqs = reqs or REQS
    res = {"gate": False, "gate_error": "", "passed": [], "failed": {}, "score": 0.0, "total": len(reqs)}
    html = Path(html)
    if not html.is_file():
        res["gate_error"] = f"{html.name} does not exist"
        return res
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            ctx = Ctx(browser, html.resolve().as_uri())
            try:
                pg = ctx.page()
                pg.wait_for_timeout(200)
                ok = pg.evaluate("typeof window.__game === 'object' && window.__game !== null")
                pg.close()
            except Exception as e:  # noqa: BLE001
                res["gate_error"] = f"does not load: {e}"[:300]
                return res
            if ctx.errors:
                res["gate_error"] = f"console errors: {ctx.errors[0][:200]}"
                return res
            if not ok:
                res["gate_error"] = "window.__game is not there"
                return res
            res["gate"] = True
            for name, fn in reqs:
                c2 = Ctx(browser, ctx.url)
                try:
                    fn(c2)
                    res["passed"].append(name)
                except Exception as e:  # noqa: BLE001 - an assertion, a JS error, a timeout: this requirement fails
                    res["failed"][name] = (str(e).splitlines() or [type(e).__name__])[0][:200]
        finally:
            browser.close()
    res["score"] = round(len(res["passed"]) / len(reqs), 4)
    return res


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(score(sys.argv[1]), indent=1))
