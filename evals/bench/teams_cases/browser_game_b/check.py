"""Headless-browser scorer for the Snake task (see request.txt). Same machinery as ../browser_game/check.py."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location("teams_bg_check", Path(__file__).resolve().parent.parent / "browser_game" / "check.py")
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)
g = _base.g


def set_(pg, js):
    pg.evaluate(f"(() => {{ const G = window.__game; {js} }})()")


def cells(pg):
    return g(pg, "G.snake.map(s => [s.x, s.y])")


def r_elements(c):
    pg = c.page()
    d = pg.evaluate("(() => { const c = document.getElementById('game'); return c && [c.width, c.height, c.tagName]; })()")
    assert d == [400, 400, "CANVAS"], f"canvas {d}"
    for i in ("score", "best", "message"):
        assert pg.evaluate(f"!!document.getElementById('{i}')"), f"no #{i}"


def r_initial(c):
    pg = c.page()
    assert g(pg, "[G.state, G.score, G.best, G.dir, G.interval]") == ["ready", 0, 0, "right", 0.15], "initial fields"
    assert cells(pg) == [[10, 10], [9, 10], [8, 10]], f"snake {cells(pg)}"
    f = g(pg, "[G.food.x, G.food.y]")
    assert all(0 <= v < 20 for v in f) and f not in cells(pg), f"food {f}"


def r_ready_static(c):
    pg = c.page()
    pg.evaluate("window.__game.step(1.0)")
    assert cells(pg) == [[10, 10], [9, 10], [8, 10]], "moved in ready"
    assert g(pg, "G.state") == "ready"


def r_start_keys(c):
    for key, d in ((" ", "right"), ("ArrowUp", "up"), ("ArrowDown", "down"), ("ArrowRight", "right")):
        pg = c.page()
        pg.keyboard.press(key)
        assert g(pg, "G.state") == "playing", f"{key!r} did not start"
        assert g(pg, "G.dir") == d, f"{key!r} dir {g(pg, 'G.dir')}"
    pg = c.page()
    pg.keyboard.press("ArrowLeft")
    assert g(pg, "G.dir") == "right", "ArrowLeft at start reversed the snake"


def r_interval(c):
    pg = c.page()
    set_(pg, "G.food = {x: 0, y: 0};")
    pg.keyboard.press(" ")
    pg.evaluate("window.__game.step(0.15)")
    assert cells(pg) == [[11, 10], [10, 10], [9, 10]], f"one move: {cells(pg)}"
    for _ in range(3):
        pg.evaluate("window.__game.step(0.05)")
    assert cells(pg)[0] == [12, 10], f"3 x 0.05 s: {cells(pg)[0]}"
    pg.evaluate("window.__game.step(0.45)")
    assert cells(pg)[0] == [15, 10], f"0.45 s: {cells(pg)[0]}"
    pg.evaluate("window.__game.step(0.07)")
    assert cells(pg)[0] == [15, 10], "moved early"
    pg.evaluate("window.__game.step(0.08)")
    assert cells(pg)[0] == [16, 10], "leftover time lost"
    assert len(cells(pg)) == 3, "length changed"


def r_turn_no_reverse(c):
    pg = c.page()
    set_(pg, "G.food = {x: 0, y: 0};")
    pg.keyboard.press(" ")
    pg.evaluate("window.__game.step(0.15)")
    pg.keyboard.press("ArrowLeft")
    pg.evaluate("window.__game.step(0.15)")
    assert cells(pg)[0] == [12, 10], f"reversed: {cells(pg)[0]}"
    pg.keyboard.press("ArrowUp")
    pg.evaluate("window.__game.step(0.15)")
    assert cells(pg)[0] == [12, 9], f"turn up: {cells(pg)[0]}"
    pg.keyboard.press("ArrowDown")
    pg.evaluate("window.__game.step(0.15)")
    assert cells(pg)[0] == [12, 8], f"reversed up->down: {cells(pg)[0]}"
    pg.keyboard.press("ArrowLeft")
    pg.evaluate("window.__game.step(0.15)")
    assert cells(pg)[0] == [11, 8], f"turn left: {cells(pg)[0]}"


def r_eat(c):
    pg = c.page()
    pg.keyboard.press(" ")
    set_(pg, "G.food = {x: 11, y: 10};")
    pg.evaluate("window.__game.step(0.15)")
    assert len(cells(pg)) == 4, f"length {len(cells(pg))}"
    assert cells(pg) == [[11, 10], [10, 10], [9, 10], [8, 10]], f"snake {cells(pg)}"
    assert g(pg, "G.score") == 10, "score"
    f = g(pg, "[G.food.x, G.food.y]")
    assert f != [11, 10] and f not in cells(pg) and all(0 <= v < 20 for v in f), f"new food {f}"
    assert pg.inner_text("#score").strip() == "Score: 10", f"HUD {pg.inner_text('#score')!r}"


def r_food_free(c):
    pg = c.page()
    set_(pg, "G.snake = []; for (let x = 0; x < 20; x++) for (let y = 0; y < 19; y++) G.snake.push({x, y}); G.snake.reverse(); G.snake.unshift({x: 5, y: 19}); G.food = {x: 6, y: 19}; G.dir = 'right';")
    pg.keyboard.press(" ")
    set_(pg, "G.dir = 'right';")
    seen = set()
    for _ in range(1):
        pg.evaluate("window.__game.step(0.15)")
        seen.add(tuple(g(pg, "[G.food.x, G.food.y]")))
    body = {tuple(s) for s in cells(pg)}
    assert not (seen & body), f"food on the snake: {seen & body}"
    assert all(0 <= x < 20 and 0 <= y < 20 for x, y in seen), f"food outside the grid {seen}"
    assert g(pg, "G.state") == "playing", f"state {g(pg, 'G.state')}"


def r_wall(c):
    for setup, step in (("G.snake=[{x:19,y:5},{x:18,y:5},{x:17,y:5}]; G.dir='right';", 1),
                        ("G.snake=[{x:0,y:5},{x:1,y:5},{x:2,y:5}]; G.dir='left';", 1),
                        ("G.snake=[{x:5,y:0},{x:5,y:1},{x:5,y:2}]; G.dir='up';", 1),
                        ("G.snake=[{x:5,y:19},{x:5,y:18},{x:5,y:17}]; G.dir='down';", 1)):
        pg = c.page()
        pg.keyboard.press(" ")
        set_(pg, setup + "G.food = {x: 10, y: 10};")
        before = cells(pg)
        pg.evaluate("window.__game.step(0.15)")
        assert g(pg, "G.state") == "over", f"no game over for {setup}"
        assert cells(pg) == before, "snake changed on death"
    assert "game over" in pg.inner_text("#message").lower(), f"message {pg.inner_text('#message')!r}"


def r_self(c):
    pg = c.page()
    pg.keyboard.press(" ")
    set_(pg, "G.snake=[{x:5,y:5},{x:5,y:6},{x:6,y:6},{x:6,y:5},{x:6,y:4},{x:5,y:4}]; G.dir='up'; G.food={x:15,y:15};")
    pg.evaluate("window.__game.step(0.15)")
    assert g(pg, "G.state") == "playing", "moving into the cell the tail leaves is allowed"
    set_(pg, "G.snake=[{x:5,y:5},{x:6,y:5},{x:6,y:6},{x:5,y:6},{x:4,y:6},{x:4,y:5},{x:4,y:4}]; G.dir='down'; G.food={x:15,y:15};")
    pg.evaluate("window.__game.step(0.15)")
    assert g(pg, "G.state") == "over", "ran into its own body"


def r_pause(c):
    pg = c.page()
    pg.keyboard.press("p")
    assert g(pg, "G.state") == "ready", "p in ready"
    set_(pg, "G.food = {x: 0, y: 0};")
    pg.keyboard.press(" ")
    pg.keyboard.press("p")
    assert g(pg, "G.state") == "paused" and "paused" in pg.inner_text("#message").lower(), "pause"
    pg.evaluate("window.__game.step(1.0)")
    assert cells(pg)[0] == [10, 10], "moved while paused"
    pg.keyboard.press("p")
    assert g(pg, "G.state") == "playing" and "paused" not in pg.inner_text("#message").lower(), "resume"
    pg.evaluate("window.__game.step(0.15)")
    assert cells(pg)[0] == [11, 10], "no move after resume"


def r_restart_best(c):
    pg = c.page()
    pg.keyboard.press(" ")
    set_(pg, "G.food = {x: 11, y: 10};")
    pg.evaluate("window.__game.step(0.15)")
    assert pg.inner_text("#best").strip() == "Best: 10", f"best HUD {pg.inner_text('#best')!r}"
    set_(pg, "G.snake=[{x:19,y:5},{x:18,y:5},{x:17,y:5}]; G.dir='right'; G.food={x:1,y:1};")
    pg.evaluate("window.__game.step(0.15)")
    assert g(pg, "G.state") == "over"
    pg.keyboard.press(" ")
    pg.keyboard.press("ArrowUp")
    assert g(pg, "G.state") == "over", "keys restart a finished game"
    pg.keyboard.press("r")
    st = g(pg, "[G.state, G.score, G.best, G.dir, G.interval]")
    assert st == ["ready", 0, 10, "right", 0.15], f"after r {st}"
    assert cells(pg) == [[10, 10], [9, 10], [8, 10]] and pg.inner_text("#message").strip() == "", "reset"
    assert pg.inner_text("#best").strip() == "Best: 10" and pg.inner_text("#score").strip() == "Score: 0", "HUD after restart"
    pg.keyboard.press(" ")
    pg.keyboard.press("r")
    assert g(pg, "G.state") == "ready", "r while playing"


def r_speed(c):
    pg = c.page()
    pg.keyboard.press(" ")
    for i in range(5):
        x = 5 + i
        set_(pg, f"G.snake=[{{x:{x},y:5}},{{x:{x - 1},y:5}},{{x:{x - 2},y:5}}]; G.dir='right'; G.food={{x:{x + 1},y:5}};")
        pg.evaluate(f"window.__game.step({g(pg, 'G.interval')} + 1e-6)")
        if i < 4:
            assert abs(g(pg, "G.interval") - 0.15) < 1e-9, f"interval changed early after food {i + 1}"
    assert abs(g(pg, "G.interval") - 0.135) < 1e-6, f"interval after 5 foods {g(pg, 'G.interval')}"


def r_hud_best_live(c):
    pg = c.page()
    pg.keyboard.press(" ")
    set_(pg, "G.food = {x: 11, y: 10};")
    pg.evaluate("window.__game.step(0.15)")
    assert g(pg, "G.best") == 10, "best not raised at once"


REQS = [("elements", r_elements), ("initial_state", r_initial), ("ready_static", r_ready_static), ("start_keys", r_start_keys),
        ("moves_per_interval", r_interval), ("turns_no_reverse", r_turn_no_reverse), ("eat_grow_score", r_eat),
        ("food_on_free_cell", r_food_free), ("wall_death", r_wall), ("self_death", r_self), ("pause", r_pause),
        ("restart_keeps_best", r_restart_best), ("speed_up", r_speed), ("best_live", r_hud_best_live)]


def score(html, reqs=None):
    return _base.score(html, reqs or REQS)


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(score(sys.argv[1]), indent=1))
