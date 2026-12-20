"""Play a browser game with real input and say whether a player could play it to the end.

    python evals/bench/playbot.py GAME_DIR --genre side|topdown [--json out.json] [--shots DIR]

The judge that plays the games found what the bench's own score could not see: a boss that cannot be hurt, enemies
that can be hit only once, a screen that stays black, a first room that can never be cleared. This bot looks for
exactly those, with no model and in a few minutes, so a team (or the studio) can check its own work and a bench can
score many builds.

Rules it keeps:
- It moves, jumps, attacks and aims only with the keyboard and mouse. It never calls a game's kill, god, damage or
  win hooks. It may call a hook that only moves it somewhere (a level select, "jump to the boss"), the way a tester
  would.
- It reads the game's state through `window.__game` without assuming names: it scans for a state string, level or room
  numbers, the player's position and health, enemies (arrays of objects with a position and health), the boss's
  health, kills and score.

Checks (each pass/fail, with numbers):
  boots     the game reaches a playing state from the title with real keys
  errors    no page errors, and none the game caught itself (`window.__game.errors`: a Forge game logs repaired NaN there)
  visible   during play the screen shows something (not near-black, not frozen)
  combat    real attacks kill an ordinary enemy
  progress  the player gets somewhere: a room or wave is cleared (top-down) or the player moves well into the level
  boss      the boss loses at least BOSS_SHARE of its health to real attacks
Each check says pass, fail, or unknown (the game doesn't show what the check needs, e.g. no enemy positions).
The verdict is `broken` if any check fails, `playable` if all pass, else `unverified`. A Forge game exposes everything
(kits/CONTRACT.md), so every check can answer; older games often hide their state.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path

BOSS_SHARE = 0.02          # the boss must lose this share of its health to real attacks (it can be hurt)
BOSS_DROPS = 3             # ... in at least this many separate hits (one hit then nothing is the "hit once ever" bug, rule 2)
COMBAT_SECONDS = 75
BOSS_SECONDS = 90
BOSS_TRIES = 3
PLAYING = re.compile(r"play|game$|^run|fight|combat|wave|level$|room|arena|boss|ingame|action", re.I)
NOT_PLAYING = re.compile(r"title|menu|pause|story|intro|card|select|levels|chapters|settings|howto|credits|"
                         r"loading|boot|over|dead|death|victory|win|complete|upgrade|boon|choose|shop|cleared", re.I)

# ---- reading the game --------------------------------------------------------------------------------------------

SCAN_JS = r"""() => {
  const g = window.__game; if (!g) return {ok: false};
  const nums = {}, strs = {}, lists = {};
  const seen = new WeakSet();
  const GETTERS = /^(info|getInfo|getState|getStats|stats|status|bossHp|getBoss|getBossHp|getPlayer|snapshot)$/;
  function walk(v, path, depth) {
    if (v === null || v === undefined) return;
    const t = typeof v;
    if (t === 'number') { nums[path] = v; return; }
    if (t === 'boolean') { nums[path] = v ? 1 : 0; return; }
    if (t === 'string') { if (v.length < 40) strs[path] = v; return; }
    if (t !== 'object' || depth > 3) return;
    if (v instanceof HTMLElement || v instanceof CanvasRenderingContext2D) return;
    if (seen.has(v)) return; seen.add(v);
    if (Array.isArray(v)) {
      nums[path + '.length'] = v.length;
      if (v.length && typeof v[0] === 'object' && v[0]) {
        const objs = v.filter(o => o && typeof o === 'object').slice(0, 200);
        const hp = o => (typeof o.hp === 'number' ? o.hp : typeof o.health === 'number' ? o.health : typeof o.life === 'number' ? o.life : null);
        const withHp = objs.filter(o => hp(o) !== null);
        if (withHp.length) {
          lists[path] = withHp.map(o => ({x: +o.x, y: +o.y, hp: hp(o),
              max: +(o.maxhp ?? o.maxHp ?? o.maxHP ?? o.hpMax ?? o.max ?? hp(o)),
              dead: !!(o.dead || o.dying || o.remove || o.removed || o.gone || o.alive === false)}));
        }
      }
      return;
    }
    let keys = Object.keys(v);
    if (depth === 0) {   // getters on the hook object and its prototype
      let p = Object.getPrototypeOf(v);
      while (p && p !== Object.prototype) { for (const k of Object.getOwnPropertyNames(p)) if (!keys.includes(k)) keys.push(k); p = Object.getPrototypeOf(p); }
    }
    for (const k of keys.slice(0, 80)) {
      if (k === 'constructor' || k.startsWith('_')) continue;
      let x;
      try { x = v[k]; } catch (e) { continue; }
      if (typeof x === 'function') {
        if (depth <= 1 && GETTERS.test(k) && x.length === 0) { try { walk(x.call(v), path ? path + '.' + k + '()' : k + '()', depth + 1); } catch (e) {} }
        continue;
      }
      walk(x, path ? path + '.' + k : k, depth + 1);
    }
  }
  walk(g, '', 0);
  return {ok: true, nums, strs, lists};
}"""

HOOKS_JS = r"""() => {
  const g = window.__game; if (!g) return [];
  const out = [];
  function walk(v, path, depth) {
    if (!v || typeof v !== 'object' || depth > 2) return;
    let keys = Object.keys(v);
    let p = Object.getPrototypeOf(v);
    while (p && p !== Object.prototype) { for (const k of Object.getOwnPropertyNames(p)) if (!keys.includes(k)) keys.push(k); p = Object.getPrototypeOf(p); }
    for (const k of keys) {
      if (k === 'constructor') continue;
      let x; try { x = v[k]; } catch (e) { continue; }
      const q = path ? path + '.' + k : k;
      if (typeof x === 'function') out.push([q, x.length]);
      else if (x && typeof x === 'object' && !Array.isArray(x) && depth < 2 && /debug|dev|cheat|test|api/i.test(k)) walk(x, q, depth + 1);
    }
  }
  walk(g, '', 0);
  return out;
}"""

CALL_JS = r"""([path, args]) => {
  const parts = path.split('.'); let o = window.__game;
  for (let i = 0; i < parts.length - 1; i++) o = o[parts[i]];
  return o[parts[parts.length - 1]](...args);
}"""

# hooks the bot may use: only ones that move it somewhere, never ones that hurt, heal or win
MOVE_ONLY = re.compile(r"^(jump|goto|go|warp|set|start|to|skip|enter|load|begin|tp|teleport|spawnAt|startRun|startLevel|newGame)", re.I)
FORBIDDEN = re.compile(r"kill|hurt|damage|dmg|god|win|lose|die|heal|hp|health|clear|setHp|cheat|invuln|unlock|score|cogs|embers|add", re.I)


def find(nums: dict, pattern: str, exclude: str | None = None) -> list[str]:
    rx, ex = re.compile(pattern, re.I), re.compile(exclude, re.I) if exclude else None
    return [k for k in nums if rx.search(k) and not (ex and ex.search(k))]


class State:
    """One reading of the game, with the parts the checks need, found by name patterns."""

    def __init__(self, raw: dict):
        self.ok = bool(raw.get("ok"))
        self.nums: dict = raw.get("nums", {})
        self.strs: dict = raw.get("strs", {})
        self.lists: dict = raw.get("lists", {})

    @property
    def state(self) -> str:
        for k in ("state", "game.state", "info().state", "getState().state", "scene", "screen", "mode"):
            if k in self.strs:
                return self.strs[k]
        return next((v for k, v in self.strs.items() if k.split(".")[-1] in ("state", "scene", "screen")), "")

    def playing(self) -> bool:
        s = self.state
        return bool(s) and bool(PLAYING.search(s)) and not NOT_PLAYING.search(s)

    def _num(self, keys: list[str]):
        return next((self.nums[k] for k in keys if k in self.nums and isinstance(self.nums[k], (int, float)) and math.isfinite(self.nums[k])), None)

    def player_xy(self):
        for xs, ys in (("player.x", "player.y"), ("game.player.x", "game.player.y"), ("playerX", "playerY"),
                       ("info().player.x", "info().player.y"), ("x", "y"), ("info().x", "info().y")):
            x, y = self._num([xs]), self._num([ys])
            if x is not None and y is not None:
                return x, y
        xs = find(self.nums, r"(^|\.)player\.(pos\.)?x$")
        if xs:
            x = self._num(xs); y = self._num([xs[0][:-1] + "y"])
            if x is not None and y is not None:
                return x, y
        return None

    def player_hp(self):
        keys = find(self.nums, r"(^|\.)(player\.)?(hp|health|life|lives)$", r"boss|enem|max|\.length")
        keys.sort(key=lambda k: ("player" not in k, len(k)))
        return self._num(keys)

    def insane(self) -> list[str]:
        """Entities whose position or health is not a number: a sure sign of a bug a player would hit."""
        bad = []
        for k, v in self.lists.items():
            for e in v:
                if not e["dead"] and not all(isinstance(e[f], (int, float)) and math.isfinite(e[f]) for f in ("x", "y", "hp")):
                    bad.append(k)
                    break
        me = None
        for xs in ("player.x", "game.player.x", "playerX"):
            if xs in self.nums:
                me = self.nums[xs]
        if me is not None and not math.isfinite(me):
            bad.append("player")
        return bad

    def enemies(self) -> list[dict]:
        out = []
        for k, v in self.lists.items():
            if re.search(r"enem|mob|foe|monster|creature", k, re.I):
                out += [e for e in v if not e["dead"]]
        return out

    def enemy_count(self):
        n = self._num(find(self.nums, r"enemyCount|enemies?Left|alive", r"max"))
        if n is not None:
            return n
        ks = [k for k in self.lists if re.search(r"enem|mob|foe|monster", k, re.I)]
        if ks:
            return sum(1 for k in ks for e in self.lists[k] if not e["dead"] and e["hp"] > 0)
        ks = find(self.nums, r"enem[a-z]*\.length$")
        return self._num(ks)

    def kills(self):
        return self._num(sorted(find(self.nums, r"(^|\.)(kills|killed|slain|enemiesKilled|kill)$"), key=len))

    def score(self):
        return self._num(sorted(find(self.nums, r"(^|\.)score$", r"best|high"), key=len))

    def progress_counters(self) -> dict:
        """Counters that only go up as a player gets somewhere: checkpoints, levels done, rooms cleared, progress."""
        keys = find(self.nums, r"(^|\.)(checkpoints?|levelsDone|levelsCleared|roomsCleared|cleared|progress|distance|maxX|furthest|camera\.x|cam\.x|camX|scrollX)$",
                    r"max|length|total")
        return {k: self.nums[k] for k in keys if isinstance(self.nums[k], (int, float)) and math.isfinite(self.nums[k])}

    def progress_mark(self):
        keys = find(self.nums, r"(^|\.)(level|levelIndex|floor|room|roomIndex|wave|waveIndex|chamber|chapter|stage|depth)$",
                    r"max|count|length|scale|t$")
        keys.sort(key=len)
        return self._num(keys)

    def boss(self):
        """(hp, max) of the boss, if the game shows one."""
        for k, v in self.lists.items():
            if re.search(r"boss", k, re.I) and v and isinstance(v[0]["hp"], (int, float)) and v[0]["hp"] >= 0:
                return v[0]["hp"], v[0]["max"] or v[0]["hp"]
        hp_keys = find(self.nums, r"boss[^.]*\.(hp|health)$|bossHp(\(\))?$|bossHP$|boss\.hp$|bossHealth$|(^|\.)boss$|getBossHp\(\)$", r"max|active|dying|intro")
        hp_keys.sort(key=len)
        hp = self._num(hp_keys)
        if hp is None or hp < 0:   # -1 and the like mean "no boss yet"
            return None
        mx = self._num(sorted(find(self.nums, r"boss[^.]*\.(maxhp|maxHp|maxHP|hpMax|max)$|bossMaxHp$|bossMax"), key=len))
        return hp, mx or None


# ---- input -------------------------------------------------------------------------------------------------------

SIDE_JUMP = ["Space", "KeyW", "ArrowUp", "KeyZ"]
SIDE_ATTACK = ["KeyJ", "KeyX"]
START_KEYS = ["Enter", "Space", "KeyJ", "KeyZ"]


class Bot:
    def __init__(self, page, genre: str, log):
        self.p, self.genre, self.log = page, genre, log
        self.down: set[str] = set()
        self.scheme = 0
        self.sweep = False
        self.sweep_from = time.time()
        self.t0 = time.time()
        self.box = page.evaluate("""() => { const c = [...document.querySelectorAll('canvas')].sort((a,b)=>b.width*b.height-a.width*a.height)[0];
            if (!c) return null; const r = c.getBoundingClientRect(); return {x:r.x,y:r.y,w:r.width,h:r.height,cw:c.width,ch:c.height}; }""")

    def read(self) -> State:
        try:
            return State(self.p.evaluate(SCAN_JS))
        except Exception:
            return State({})

    def hold(self, keys: set[str]):
        for k in self.down - keys:
            self.p.keyboard.up(k)
        for k in keys - self.down:
            self.p.keyboard.down(k)
        self.down = set(keys)

    def release(self):
        self.hold(set())

    def tap(self, key: str):
        self.p.keyboard.press(key)

    def to_screen(self, x, y, view=None):
        b = self.box
        if not b:
            return 640, 360
        if view:   # world -> canvas guess: centre on the player when the world is bigger than the canvas
            px, py = view
            sx = b["x"] + b["w"] / 2 + (x - px) * b["w"] / max(b["cw"], 1)
            sy = b["y"] + b["h"] / 2 + (y - py) * b["h"] / max(b["ch"], 1)
            return sx, sy
        return b["x"] + x * b["w"] / max(b["cw"], 1), b["y"] + y * b["h"] / max(b["ch"], 1)

    # -- one step of play toward a target (a point in game units) or exploring if there is none
    def step(self, target=None, me=None, aggressive=True):
        t = time.time() - self.t0
        if self.genre == "side":
            keys = set()
            if target and me:
                go_right = target[0] > me[0]
                if abs(target[0] - me[0]) < 30:
                    go_right = int(t * 2) % 2 == 0
            elif self.sweep:   # blind: walk in first, then sweep back and forth where the fight is
                since = time.time() - self.sweep_from
                go_right = True if since < 14 else int(since / 1.3) % 2 == 0
            else:
                go_right = True
            keys.add("KeyD" if go_right else "KeyA")
            keys.add("ArrowRight" if go_right else "ArrowLeft")
            if int(t * 5) % (6 if self.sweep else 3) == 0:
                keys.add(SIDE_JUMP[int(t) % len(SIDE_JUMP)])
            self.hold(keys)
            if aggressive:
                for k in SIDE_ATTACK:
                    self.tap(k)
            self.p.wait_for_timeout(110)
            return
        # top-down: three control schemes, tried in turn until one hurts something
        move = set()
        if target and me:
            dx, dy = target[0] - me[0], target[1] - me[1]
            dist = math.hypot(dx, dy) or 1
            # keep some distance and circle, the way a player does against a shooter's enemies
            ang = math.atan2(dy, dx) + (math.pi / 2 if dist < 140 else 0) * (1 if int(t / 3) % 2 else -1)
            mx, my = math.cos(ang), math.sin(ang)
        else:
            ang = t * 0.9
            mx, my = math.cos(ang), math.sin(ang)
        if self.scheme in (0, 1):
            if mx > 0.35: move.add("KeyD")
            if mx < -0.35: move.add("KeyA")
            if my > 0.35: move.add("KeyS")
            if my < -0.35: move.add("KeyW")
        else:
            if mx > 0.35: move.add("ArrowRight")
            if mx < -0.35: move.add("ArrowLeft")
            if my > 0.35: move.add("ArrowDown")
            if my < -0.35: move.add("ArrowUp")
        aim = set()
        if self.scheme == 0 and target and me:   # twin-stick: arrows fire toward the target
            dx, dy = target[0] - me[0], target[1] - me[1]
            if dx > 20: aim.add("ArrowRight")
            if dx < -20: aim.add("ArrowLeft")
            if dy > 20: aim.add("ArrowDown")
            if dy < -20: aim.add("ArrowUp")
        elif self.scheme == 0:
            aim.add(["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp"][int(t * 2) % 4])
        self.hold(move | aim)
        if self.scheme in (1, 2):   # mouse aim and click / J to fire
            if target:
                sx, sy = self.to_screen(*target, view=me if self.box and (self.box["cw"] < 1600) and me and (abs(me[0]) > self.box["cw"] or abs(me[1]) > self.box["ch"]) else None)
            else:
                sx, sy = 640 + 300 * math.cos(t * 2), 360 + 200 * math.sin(t * 2)
            self.p.mouse.move(sx, sy)
            self.p.mouse.down(); self.p.wait_for_timeout(40); self.p.mouse.up()
            self.tap("KeyJ")
        self.p.wait_for_timeout(100)


# ---- the checks --------------------------------------------------------------------------------------------------

def nearest(enemies, me):
    live = [e for e in enemies if e["hp"] > 0 and math.isfinite(e["x"]) and math.isfinite(e["y"])]
    if not live:
        return None
    if not me:
        return live[0]
    return min(live, key=lambda e: math.hypot(e["x"] - me[0], e["y"] - me[1]))


def start_play(bot: Bot, s: State) -> bool:
    """From the title to a playing state, with keys only (and a click, for games that wait for one)."""
    for i in range(14):
        s = bot.read()
        if s.playing():
            return True
        k = START_KEYS[0] if i % 3 != 2 else START_KEYS[i % len(START_KEYS)]
        if i == 4 and bot.box:
            bot.p.mouse.click(bot.box["x"] + bot.box["w"] / 2, bot.box["y"] + bot.box["h"] / 2)
        bot.tap(k)
        bot.p.wait_for_timeout(700)
    return bot.read().playing()


def ensure_playing(bot: Bot) -> bool:
    s = bot.read()
    if s.playing():
        return True
    st = s.state.lower()
    if re.search(r"upgrade|boon|choose|shop|cleared", st):   # pick the first card and go on
        bot.tap("Digit1"); bot.p.wait_for_timeout(250); bot.tap("Enter"); bot.p.wait_for_timeout(500)
    elif re.search(r"story|intro|card|level", st):
        bot.tap("Enter"); bot.p.wait_for_timeout(500)
    return bot.read().playing()


def frame_stats(page) -> dict:
    from PIL import Image, ImageStat
    import io
    im = Image.open(io.BytesIO(page.screenshot())).convert("L").resize((320, 180))
    st = ImageStat.Stat(im)
    hist = im.histogram()
    return {"mean": st.mean[0], "sd": st.stddev[0], "bright": sum(hist[48:]) / sum(hist), "img": im}


def check_visible(bot: Bot) -> dict:
    shots = []
    for i in range(5):
        bot.step()
        bot.p.wait_for_timeout(500)
        shots.append(frame_stats(bot.p))
    bot.release()
    from PIL import ImageChops, ImageStat
    changes = [ImageStat.Stat(ImageChops.difference(a["img"], b["img"])).mean[0] for a, b in zip(shots, shots[1:])]
    mean = sum(s["mean"] for s in shots) / len(shots)
    sd = sum(s["sd"] for s in shots) / len(shots)
    bright = sum(s["bright"] for s in shots) / len(shots)
    moving = max(changes) if changes else 0
    # near-black and flat is a blank screen; a dark but detailed scene (sd high) passes
    ok = not (sd < 7 and mean < 16) and moving > 0.15
    return {"pass": ok, "mean": round(mean, 1), "sd": round(sd, 1), "bright": round(bright, 3), "change": round(moving, 2)}


def follow(prev: list[dict], now: list[dict]) -> list[dict]:
    """Match this frame's enemies (2+ hp) to last frame's by place and max hp, and count each one's separate hp drops."""
    out = []
    used = set()
    for e in now:
        if not (math.isfinite(e.get("hp", math.nan)) and math.isfinite(e.get("x", math.nan)) and math.isfinite(e.get("y", math.nan))):
            continue
        mx = e.get("max") if math.isfinite(e.get("max") or math.nan) else e["hp"]
        if mx < 2:
            continue
        best, bd = None, 90.0
        for i, p in enumerate(prev):
            d = abs(p["x"] - e["x"]) + abs(p["y"] - e["y"])
            if i not in used and p["max"] == mx and d < bd:
                best, bd = i, d
        drops = 0
        if best is not None:
            used.add(best)
            drops = prev[best]["drops"] + (1 if e["hp"] < prev[best]["hp"] - 1e-6 else 0)
        out.append({"x": e["x"], "y": e["y"], "hp": e["hp"], "max": mx, "drops": drops})
    return out


def check_combat(bot: Bot, seconds: float) -> dict:
    """Play for a while with real input; an enemy must die (kills up, an enemy gone, or one at 0 hp)."""
    s0 = bot.read()
    k0, sc0, p0, me0 = s0.kills(), s0.score(), s0.progress_mark(), s0.player_xy()
    c0 = s0.progress_counters()
    seen_hp: dict = {}
    insane: dict = {}
    aimed_s = 0.0
    tracked: list[dict] = []   # enemies with 2+ hp, followed frame to frame: how many separate times each lost hp (rule 2)
    hit_once_aimed = 0.0       # seconds spent aiming at an enemy that lost hp once and never again
    multi = 0                  # the most separate hp drops seen on one enemy
    died = 0
    hp_dropped = 0.0
    best_x = me0[0] if me0 else None
    end = time.time() + seconds
    scheme_t = time.time()
    hurt_since_scheme = False
    deaths = 0
    t_kill = None
    progressed = False
    watch_until = time.time() + 6   # first watch the enemies for a few seconds without attacking
    while time.time() < watch_until:
        s = bot.read()
        for k in s.insane():
            insane[k] = insane.get(k, 0) + 1
        bot.step(None, None, aggressive=False) if bot.genre == "side" else bot.p.wait_for_timeout(150)
    bot.release()
    while time.time() < end:
        if not ensure_playing(bot):
            st = bot.read().state.lower()
            if re.search(r"over|dead|death", st):
                deaths += 1
                bot.release(); bot.tap("Enter"); bot.p.wait_for_timeout(900)
                start_play(bot, bot.read())
            elif re.search(r"victory|win|complete", st):
                progressed = True
                break
            else:
                bot.tap("Enter"); bot.p.wait_for_timeout(400)
            continue
        s = bot.read()
        me = s.player_xy()
        foes = s.enemies()
        tgt = nearest(foes, me)
        t_step = time.time()
        bot.step((tgt["x"], tgt["y"]) if tgt else None, me)
        if tgt and me:
            aimed_s += time.time() - t_step
        s = bot.read()
        tracked = follow(tracked, s.enemies())
        multi = max([multi] + [t["drops"] for t in tracked])
        if tgt and me and any(t["drops"] == 1 and t["max"] >= 2 and abs(t["x"] - tgt["x"]) < 40 and abs(t["y"] - tgt["y"]) < 40 for t in tracked):
            hit_once_aimed += time.time() - t_step
        # enemies: count a death when one at full health before is gone or at 0
        total_now = sum(e["hp"] for e in s.enemies() if math.isfinite(e["hp"]))
        if seen_hp.get("_total") is not None and total_now < seen_hp["_total"]:
            hp_dropped += seen_hp["_total"] - total_now
            hurt_since_scheme = True
        seen_hp["_total"] = total_now
        k, sc = s.kills(), s.score()
        if k is not None and k0 is not None and k > k0:
            died = max(died, int(k - k0))
        n = s.enemy_count()
        if "n" in seen_hp and n is not None and seen_hp["n"] is not None and n < seen_hp["n"] and not s.state.lower().startswith("title"):
            died = max(died, 1)
        seen_hp["n"] = n
        if died and t_kill is None:
            t_kill = round(seconds - (end - time.time()), 1)
        pm = s.progress_mark()
        if pm is not None and p0 is not None and pm > p0:
            progressed = True
        for ck, cv in s.progress_counters().items():
            base = c0.get(ck)
            if base is not None and cv > base + (200 if re.search(r"cam|scroll|distance|maxX|furthest", ck, re.I) else 0):
                progressed = True
        if me and best_x is not None:
            best_x = max(best_x, me[0])
        # top-down: change control scheme if nothing got hurt for 12 s
        if bot.genre != "side" and time.time() - scheme_t > 12 and not hurt_since_scheme and not died:
            bot.scheme = (bot.scheme + 1) % 3
            scheme_t = time.time()
        if died and progressed:
            break
    bot.release()
    s = bot.read()
    walked = None
    if bot.genre == "side" and me0 and best_x is not None:
        walked = best_x - me0[0]
        if walked > 600:
            progressed = True
    sc = s.score()
    if not died and sc is not None and sc0 is not None and sc > sc0 and hp_dropped == 0:
        pass   # score alone (pickups) is not a kill
    bad = {k: n for k, n in insane.items() if n >= 5 and re.search(r"enem|boss|mob|foe|player", k, re.I)}
    once_only = multi < 2 and hit_once_aimed >= 15     # a 2+ hp enemy took a hit, then nothing more for 15 s of aiming at it
    # a fight with no kill only counts as a failure when the bot could see and aim at the enemies the whole time
    verdict = False if bad or once_only else True if died > 0 else (False if aimed_s >= 30 else None)
    return {"pass": verdict, "kills": died, "aimed_s": round(aimed_s), "broken_entities": bad, "most_hits_on_one": multi,
            "hit_once_then_immune_s": round(hit_once_aimed),  "hp_dropped": round(hp_dropped, 1), "first_kill_s": t_kill,
            "deaths": deaths, "progress": progressed, "walked": None if walked is None else round(walked),
            "scheme": bot.scheme, "found_enemies": bool(s.enemies()) or s.enemy_count() is not None}


def boss_hooks(bot: Bot) -> list[str]:
    hooks = bot.p.evaluate(HOOKS_JS)
    names = [h for h, n in hooks if re.search(r"boss", h, re.I) and not FORBIDDEN.search(h.split(".")[-1].replace("Boss", "").replace("boss", ""))
             and not re.search(r"kill|hurt|damage|dmg|win|defeat", h, re.I)]
    names.sort(key=lambda h: (not MOVE_ONLY.search(h.split(".")[-1]), len(h)))
    return names


LEVEL_HOOK = re.compile(r"(^|\.)(jump|warp|setLevel|gotoLevel|goto|startLevel|setWave|jumpToRoom|jumpToWave|jumpTo|gotoChamber|setRoom|level|startRun)$", re.I)


def level_hooks(bot: Bot) -> list[str]:
    return [h for h, n in bot.p.evaluate(HOOKS_JS) if LEVEL_HOOK.search(h) and n >= 1 and not FORBIDDEN.search(h.split(".")[-1])]


def go_to_boss(bot: Bot) -> str | None:
    hooks = boss_hooks(bot)
    if not hooks:   # no boss hook: try the last levels through a level hook, highest first
        s = bot.read()
        top = s._num(find(s.nums, r"levelCount$|levels\.length$|BOSS_ROOM$|rooms?\.length$|waves\.length$|floors$"))
        guesses = ([int(top), int(top) - 1] if top else []) + list(range(12, -1, -1))
        for h in level_hooks(bot):
            for n in dict.fromkeys(guesses):
                try:
                    bot.p.evaluate(CALL_JS, [h, [n]])
                except Exception:
                    continue
                bot.p.wait_for_timeout(700)
                for _ in range(5):
                    if ensure_playing(bot):
                        break
                    bot.tap("Enter"); bot.p.wait_for_timeout(400)
                for _ in range(10):
                    if bot.read().boss():
                        return f"{h}({n})"
                    bot.step(); bot.p.wait_for_timeout(200)
                bot.release()
        return None
    for h in hooks:
        try:
            bot.p.evaluate(CALL_JS, [h, []])
        except Exception:
            continue
        bot.p.wait_for_timeout(900)
        for _ in range(6):
            if ensure_playing(bot):
                break
            bot.tap("Enter"); bot.p.wait_for_timeout(500)
        # some games need a moment (an intro, the boss waking) before it shows
        for _ in range(8):
            if bot.read().boss():
                return h
            bot.step(); bot.p.wait_for_timeout(250)
        bot.release()
        return h
    return None


def check_boss(bot: Bot, seconds: float, tries: int) -> dict:
    best = 0.0
    used = None
    detail = []
    targeted = False
    most_drops = 0
    stuck_after_one = False
    bot.sweep = True
    for attempt in range(tries):
        used = go_to_boss(bot)
        if not used:
            return {"pass": None, "why": "no hook that moves to the boss", "best_share": 0}
        bot.sweep_from = time.time()
        s = bot.read()
        b = s.boss()
        seen_max = b[1] if b and b[1] else (b[0] if b else None)
        start_hp = b[0] if b else None
        low = start_hp
        drops, prev_hp, since_drop = 0, start_hp, 0.0
        end = time.time() + seconds
        while time.time() < end:
            if not ensure_playing(bot):
                st = bot.read().state.lower()
                if re.search(r"victory|win|complete", st) and start_hp:
                    low = 0
                    break
                if re.search(r"over|dead|death", st):
                    break
                bot.tap("Enter"); bot.p.wait_for_timeout(300)
                continue
            s = bot.read()
            b = s.boss()
            me = s.player_xy()
            tgt = None
            for k, v in s.lists.items():
                if re.search(r"boss", k, re.I) and v:
                    tgt = (v[0]["x"], v[0]["y"])
            if tgt is None:
                bx, by = s._num(find(s.nums, r"boss[^.]*\.x$")), s._num(find(s.nums, r"boss[^.]*\.y$"))
                tgt = (bx, by) if bx is not None and by is not None else None
            if tgt is not None and me:
                targeted = True
            if tgt is None:
                foe = nearest(s.enemies(), me)
                tgt = (foe["x"], foe["y"]) if foe else None
            t_step = time.time()
            bot.step(tgt, me)
            if b:
                if start_hp is None:
                    start_hp, seen_max = b[0], b[1] or b[0]
                    prev_hp = b[0]
                if math.isfinite(b[0]):
                    low = b[0] if low is None else min(low, b[0])
                    if prev_hp is not None and b[0] < prev_hp - 1e-6:
                        drops += 1
                        since_drop = 0.0
                    elif drops and tgt is not None and me:
                        since_drop += time.time() - t_step
                    prev_hp = b[0]
                if b[0] <= 0:
                    break
        bot.release()
        most_drops = max(most_drops, drops if low != 0 else 99)
        if drops == 1 and since_drop >= 30:
            stuck_after_one = True               # one hit landed, then 30 s of hitting at it did nothing (rule 2)
        if start_hp and seen_max:
            share = max(0.0, (start_hp - (low if low is not None else start_hp)) / seen_max)
            best = max(best, share)
            detail.append({"start": start_hp, "low": low, "max": seen_max, "share": round(share, 3)})
        else:
            detail.append({"start": None, "why": "no boss health found"})
        if best >= BOSS_SHARE and most_drops >= BOSS_DROPS:
            break
    seen = any(d.get("start") for d in detail)
    if stuck_after_one and most_drops < 2:
        verdict = False
    elif best >= BOSS_SHARE and most_drops >= BOSS_DROPS:
        verdict = True
    elif not seen:
        verdict = None                       # never saw the boss's health: can't tell
    elif best == 0 and targeted:
        verdict = False                      # it knew where the boss was, hit at it for minutes, and nothing
    else:
        verdict = None                       # blind, or some damage: a better player might do it
    return {"pass": verdict, "best_share": round(best, 3), "drops": most_drops, "hook": used, "aimed": targeted, "tries": detail}


def run(game_dir: Path, genre: str, shots: Path | None = None, log=print) -> dict:
    from playwright.sync_api import sync_playwright
    index = game_dir / "game" / "index.html" if (game_dir / "game" / "index.html").exists() else game_dir / "index.html"
    out: dict = {"game": str(game_dir), "genre": genre}
    t0 = time.time()
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page(viewport={"width": 1280, "height": 720})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)[:200]))
        page.goto(index.resolve().as_uri())
        page.wait_for_timeout(1500)
        bot = Bot(page, genre, log)
        s = bot.read()
        out["hook"] = s.ok
        ok = start_play(bot, s)
        out["boots"] = {"pass": ok, "state": bot.read().state}
        if shots:
            shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(shots / "1_play.png"))
        out["visible"] = check_visible(bot) if ok else {"pass": None}
        out["combat"] = check_combat(bot, COMBAT_SECONDS) if ok else {"pass": None}
        out["progress"] = {"pass": True if out["combat"].get("progress") else None}
        if shots:
            page.screenshot(path=str(shots / "2_after_combat.png"))
        out["boss"] = check_boss(bot, BOSS_SECONDS, BOSS_TRIES) if ok else {"pass": None}
        if shots:
            page.screenshot(path=str(shots / "3_boss.png"))
        try:   # errors the game caught itself (a Forge game logs repaired NaN and the like here)
            own = page.evaluate("(window.__game && Array.isArray(window.__game.errors)) ? window.__game.errors.slice(0, 3).map(String) : []")
        except Exception:
            own = []
        out["boots"]["pass"] = ok
        out["errors"] = {"pass": not errors and not own, "page": errors[:3], "game": own}
        b.close()
    checks = ("boots", "errors", "visible", "combat", "progress", "boss")
    out["failed"] = [c for c in checks if out[c]["pass"] is False]
    out["unknown"] = [c for c in checks if out[c]["pass"] is None]
    out["verdict"] = "broken" if out["failed"] else "playable" if not out["unknown"] else "unverified"
    out["playable"] = out["verdict"] == "playable"
    out["seconds"] = round(time.time() - t0)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("game", type=Path)
    ap.add_argument("--genre", choices=("side", "topdown"), required=True)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--shots", type=Path)
    a = ap.parse_args()
    r = run(a.game, a.genre, a.shots)
    if a.json:
        a.json.write_text(json.dumps(r, indent=1))
    print(json.dumps({k: r[k] for k in ("verdict", "failed", "unknown", "seconds")}))
    for c in ("boots", "errors", "visible", "combat", "progress", "boss"):
        print(f"  {c:9} {json.dumps(r[c])[:400]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
