# Forge side-scroller kit (v0.1): make a whole game by writing only content

The kit in `kit/` is a finished side-scrolling action platformer: it runs the loop, reads the keys, moves the player,
runs enemies and a boss, shows every menu, plays sound, saves, and exposes the test hooks in `../CONTRACT.md`.
You write three small files that say what the game **is**: its name and colours, how things look, and what the levels hold.
You never touch `kit/`.

Two finished games are in `examples/`. Copy one and change it:
- **`starter/game/`** is where a new game starts (the studio copies it into your project as `game/`). It runs at once, with Tiny
  Tower's levels as placeholders and an **empty art file**: replace the levels, and draw every piece of art.
- `examples/tinydemo/` is the small one (3 levels, a simple boss): read it to see how things are done, don't copy it.
- `examples/sporelight/` is a big one (5 levels, a 3-phase boss, custom art, darkness, music).

## 1. The folder

```
mygame/
  game/
    index.html            loads the kit, then your content (copy it from tinydemo and change the <title>)
    content/
      config.js           title, palette, feel, story, texts
      art.js              ALL the drawing: the kit draws no art of its own
      levels.js           enemies, levels and the boss, as data
```

`index.html` is exactly this (only the paths and the title change). The kit files must stay in this order:

```html
<!DOCTYPE html><html><head><meta charset="utf-8"><title>MY GAME</title>
<link rel="stylesheet" href="../../../kit/forge.css"></head><body>
<div id="wrap"><canvas id="game" width="960" height="540" tabindex="0"></canvas></div>
<script src="../../../kit/core.js"></script>   <script src="../../../kit/engine.js"></script>
<script src="../../../kit/world.js"></script>  <script src="../../../kit/actors.js"></script>
<script src="../../../kit/boss.js"></script>   <script src="../../../kit/art_base.js"></script>
<script src="../../../kit/game.js"></script>   <script src="../../../kit/screens.js"></script>
<script src="content/config.js"></script>
<script src="content/art.js"></script>
<script src="content/levels.js"></script>
</body></html>
```

Fix the `../../../kit/` part so it points at the real `kit/` folder. The game starts by itself when the page has loaded.
Open `index.html` by double-clicking it (file://); no server. Plain scripts, no modules.

Every content file starts with `"use strict";` and fills one slot on `Forge.content`:

| slot | file | what it is |
|---|---|---|
| `Forge.content.config` | config.js | an object |
| `Forge.content.art` | art.js | an object of draw functions |
| `Forge.content.enemies` | levels.js | `{ kindName: {...} }` |
| `Forge.content.legend` | levels.js | optional: letter -> enemy kind, for tile grids |
| `Forge.content.levels` | levels.js | an array of level objects |
| `Forge.content.boss` | levels.js | the boss object (needs one level with `boss: true`) |

## 2. What the kit does for you

Loop with a fixed 60 Hz step; keyboard input with rebinding; run, jump (variable height, coyote time, jump buffer), dash,
attack; camera with look-ahead and shake; particles, hit-stop, flash, floating text; procedural sound and music (no files);
saving (volume, unlocked levels, key bindings); tile collision, one-way platforms, moving platforms, spikes, checkpoints,
pickups, exits; five enemy behaviours; projectiles; a boss with phases; and the screens: title, story card, level select,
settings (volume, shake, **key remapping**), how to play, pause, level clear, game over, victory. All screens work with the
keyboard (arrows or W/S move, Enter or Space confirm, Esc goes back). Fades always finish. It guards against NaN, draws at
960x540 and scales with CSS, draws a rim light on the player, and publishes `window.__game` for testers.
You do not write any of that.

## 3. config.js

```js
Forge.content.config = {
  id: 'mygame',                    // save-file name; keep it unique
  title: 'MY GAME',                // big title text
  subtitle: 'a short tagline',     // under the title (also called tagline)
  footer: 'small line at the bottom of the title screen',
  palette: {                       // any colour you leave out has a default; all are '#rrggbb'
    bgTop: '#101830', bgBot: '#243a5c',   // sky gradient
    far: '#1a2848', mid: '#22345c', near: '#101a30',   // hills, far to near
    ground: '#3a4a66', groundLight: '#5a7096', groundDark: '#1a2236', crust: '#6fd28f',
    accent: '#7dffd8', accent2: '#ffd9a0',     // UI colours
    text: '#c8d8e4', ink: '#fff6dd',           // body text, bright text
    title: ['#fffdf3', '#ffd9a0', '#ff9d5c'],  // title gradient, top to bottom
    titleGlow: 'rgba(255,170,90,0.75)',
    player: '#ffd166', enemy: '#c0507a', boss: '#a03060', coin: '#ffe08a', heal: '#ff7aa8',
    hazard: '#ff6b6b', danger: '#ff8a9c', rim: '#ffffff',
    bossBar: ['#ff3b6b', '#ff85b8', '#ffd166']
  },
  feel: { runSpeed: 268, jumpVel: 690 },       // override any FEEL number (list below)
  player: { w: 26, h: 38, maxHp: 5, damage: 1 },
  abilities: { dash: true },                   // false removes the dash (and hides it everywhere)
  controls: { jump: ['Space', 'KeyZ'] },       // optional default keys: left right up down jump attack dash pause
  coinDropChance: 0.25,                        // chance a dead enemy drops a coin
  coinScore: 0,                                // score per coin
  vignette: 0.5, scanlines: 0,                 // 0 turns them off
  rim: { on: true, color: '#ffffff', blur: 7 },
  lowHealthPulse: true,
  story: { title: 'MY GAME', lines: ['First line.', 'Second line.'], seconds: 16 },   // shown on a new game; leave out for none
  text: {                                      // every one optional
    start: 'START GAME', continue: 'CONTINUE', levelSelect: 'LEVEL SELECT', levelWord: 'LEVEL',
    levelClear: 'LEVEL CLEAR', bossClear: 'BOSS DEFEATED', gameOver: 'GAME OVER', gameOverSub: '',
    victory: 'YOU WIN', victorySub: '', checkpointWord: 'CHECKPOINT', healWord: 'HEAL',
    clearLine: [['COINS', 'coins'], ['KILLS', 'kills'], ['TIME', 'time']]     // [label, stat]
  },
  victoryRows: [['COINS', 'coins'], ['TIME', 'time'], ['SCORE', 'score']],     // stats: coins kills deaths time score
  howto: [['SOME KEY', 'extra how-to-play line']], howtoNotes: ['A line of advice.'],
  music: { cave: { bpm: 106, root: 49, scale: [0, 2, 3, 7, 8], pad: 'sawtooth', arp: [0, 3, 2, 4], drums: 1 } },   // see below
  sfx: { jump: function (A) { A.tone({ f: 300, f2: 640, dur: 0.15, type: 'triangle', gain: 0.2 }); } }
};
```

**Feel numbers** (`config.feel`, and live in `window.__game.feel`): `gravity` (1900), `runSpeed` (268), `accel` (2800),
`decel` (3000), `airControl` (0.68), `jumpVel` (690; jump height = jumpVel² / 2·gravity, about 3 tiles), `jumpCut` (1.9),
`coyoteMs` (100), `bufferMs` (130), `dashSpeed` (660), `dashMs` (160), `attackMs` (260), `attackReach` (46), `hitstopMs` (55),
`shake` (1), `knockback` (1), `invulnMs` (1150), `enemySpeedMul` (1), `enemyHpMul` (1), `bossHpMul` (1).

**Music**: a level's `music` names a track. Built-in tracks: `title`, `play` (the default), `boss`, `win`. Add your own under
`config.music` (fields: `bpm`, `root` = base note in Hz, `scale` = semitone steps, `pad` = oscillator type, `arp` = scale
indices, `drums` 0/1/2). The title screen plays `title`; the victory screen plays `win`.

## 4. levels.js

### Enemies

```js
Forge.content.enemies = {
  slime: { behavior: 'walker', w: 30, h: 24, hp: 2, speed: 48, score: 15, color: '#6fd28f' },
  ...
};
```

Every enemy has `behavior` (below), `w`, `h`, `hp`, `speed`, `dmg` (contact damage, default 1), `score`, `kb` (knockback),
optional `color` (your art may use it). The rest depends on the behaviour; defaults are in `kit/actors.js`:

| behavior | does | extra fields |
|---|---|---|
| `walker` | patrols, turns at ledges and walls | `chase: true`, `sight`, `sightY`, `chaseMul` |
| `flyer` | drifts toward the player with a wobble | `sense` (vertical range), `sight` |
| `shooter` | stands still, turns, charges, fires | `chargeS` (charge seconds), `range`, `rangeY`, `muzzle:{x,y}`, `shot:{speed,g,life,dmg,size,count,spread}` |
| `charger` | patrols; when the player is level and near it winds up, charges, recovers | `sight`, `sightY`, `windS`, `chargeSpeed`, `chargeS`, `recoverS`, `stunS` (a stun after the charge; it takes double damage then), `windSfx` |
| `hopper` | hops toward the player | `hopS:[min,max]`, `hopVy`, `hopVx`, `sight`, `explode:{fuse,trigger,blast,hurt,dmg}` (a mine) |

### A level

```js
{ name: 'MEADOW', sub: 'Level 1', intro: 'One line.\nAnother line.',     // shown as a banner at the start
  theme: { skyTop: '#7ec8ff', skyBot: '#d8f0ff', far: '#a8d8a0', mid: '#7cc47c', near: '#4aa060' },  // free-form; art reads it
  music: 'play', dark: 0,           // dark 0..1 makes the level dim, with light around the player and pickups
  boss: false,                      // true on exactly one level: it has the boss
  grid: [ '....', ... ],            // tile rows (below)
  legend: { g: 'slime' },           // letters used in this grid (or set Forge.content.legend once)
  // optional exact-pixel lists, all combine with the grid:
  platforms: [{ x, y, w, h, oneway: true, kind: 'float' }],      // solid unless oneway
  hazards:   [{ x, y, w, h, hang: false }],
  movers:    [{ x, y, w, axis: 'x', from: 400, to: 700, speed: 80, phase: 0 }],   // or tiles: { col, row, tiles, axis, from, to }
  pickups:   [{ x, y, kind: 'coin' }],                            // 'coin' or 'heal'
  checkpoints: [{ x, y }],                                        // y = the floor under it
  spawns:    [{ kind: 'slime', x, y }],                           // x = centre, y = feet;  or { kind, col, row }
  exit: { x, y }, playerStart: { x, y }, bossSpawn: { x, y },     // y = feet / floor
  arena: [4, 42]                                                  // boss level: playable columns for the boss
}
```

**The grid** is an array of strings, one per tile row (a tile is 40x40 px). Rows may differ in length (short ones are padded)
and a space means empty. Make the level about 14-16 rows tall; the camera scrolls with the player.

| char | meaning |
|---|---|
| `#` | solid block (neighbouring blocks merge) |
| `=` | one-way platform: jump up through it, stand on it; Down + Jump drops through |
| `^` / `v` | spikes on the floor of the tile / hanging from its ceiling |
| `P` | player start (needed) |
| `X` | exit (needed on every level without a boss) |
| `C` | checkpoint |
| `B` | boss spawn (boss level) |
| `*` / `+` | coin / heal pickup |
| a letter or digit from `legend` | an enemy standing on the bottom of that tile |
| `.` | empty |

Jump reach (defaults): up 3 tiles, across about 4. Keep gaps at 3 or less and add `=` platforms over wide pits.
The kit adds walls at both edges and a ceiling, and falling into a pit costs 1 hp and sends the player to the last checkpoint.

### The boss

```js
Forge.content.boss = {
  name: 'THE SLIME KING', w: 120, h: 104, hp: 24, color: '#6fd28f', score: 1000,
  wakeRange: 520,        // asleep until the player is this near (or hurts it); it is hittable even asleep
  introS: 1.6,           // seconds of waking up
  phaseS: 1.5,           // the unhittable pause when a phase starts
  hover: 0,              // 0-100: a flying boss still hangs within the player's reach
  chase: 0,              // px/s: walk toward the player between attacks
  hurt: [ { x: 20, y: 0, w: 80, h: 40, mult: 2, label: 'CROWN' }, { x: 0, y: 0, w: 120, h: 104, mult: 1 } ],   // boxes (relative to the boss's top-left) and damage multiplier
  contact: { x: 10, y: 10, w: 100, h: 94 },    // touching this hurts the player
  phases: [
    { below: 1.01, cool: [1.4, 2.0], attacks: ['stomp', 'spit'] },          // used while hp fraction <= below
    { below: 0.5,  cool: [1.0, 1.5], attacks: ['stomp', 'spit', 'rush'] }   // pick randomly from `attacks`; cool = pause between attacks
  ],
  attacks: {
    stomp: { dur: 1.6, sfx: 'roar', events: [ { at: 0.6, do: 'wave', dir: 'both', speed: 300, shake: 14 } ], exposed: [0.9, 1.6] },
    spit:  { dur: 1.8, events: [ { at: 0.4, do: 'shoot', aim: 'player', count: 3, spread: 0.3, speed: 260, g: 120,
                                   repeat: { n: 2, every: 0.5 } } ] },
    rush:  { dur: 2.2, faceUntil: 0.6, move: { from: 0.6, to: 2.0, speed: 380 } }      // dash across; hitting the arena edge stuns it
  },
  animate: function (b, dt, env) { /* optional: set your own fields on b for the art, e.g. arm angles */ }
};
```

An attack has `dur` (seconds), optional `sfx`, `faceUntil` (turns toward the player until then), `exposed: [from, to]`
(`b.exposed` is true then, for the art), `move`, and a list of `events`. An event has `at` (seconds into the attack), `do`, and:

- `do: 'wave'`: ground shockwave. `dir` (`-1`, `1`, `'both'`), `ox`, `speed`.
- `do: 'shoot'`: projectiles. `aim` (`'player'` or an angle), `count`, `spread`, `speed`, `g`, `life`, `oy`, `vyBias`, `size`.
- `do: 'debris'`: falling rocks. `n`.
- `do: 'pillar'`: telegraphed ground eruptions around the player. `n`, `spread`, `stagger`.
- `do: 'summon'`: enemies. `kinds` (array, or `{1: [...], 2: [...]}` by phase), `n`, `spread`, `flyHeight`.
- anything with `sfx`, `shake`, `flash` or `stop` (hit-stop seconds) also does that.
- `minPhase` limits an event to later phases; `repeat: { n, every }` repeats it.

Numbers can grow with the phase: `n: 2, nPerPhase: 1` or `nByPhase: [2, 3, 4]` (works for `n, speed, count, dur`).

The kit keeps the boss fair (rule 5): it is hittable by the ordinary attack standing or jumping, every unhittable stretch
(`invuln: [from, to]` on an attack, or a phase change) is followed by at least 1.5 s hittable, and a phase never starts
before that. Its hp bar, wake-up, death and the win flow are done for you.

## 5. art.js

Every function is `(ctx, thing, env)`; `ctx` is the 2D canvas context, already translated to the world (except `heart`,
`coinIcon`, `titleHero`, which draw on screen). `env.t` is the clock in seconds, `env.theme` the level's `theme` object,
`env.level` the level, `env.pal(name)` a palette colour. Helpers you may use: `clamp lerp rgba(hex, a) mixHex(a, b, t)
hash1 hash2 makeRNG(seed) offscreen(w, h) txt(ctx, str, x, y, opts)` and `Forge.Cam`.
Draw everything inside `ctx.save() / ctx.restore()` and never throw. **The kit has no default art.** A piece you leave out is drawn as a
magenta box saying `ART: <name>`, and `window.__game.errors` gets `art.<name> is missing` the first time it shows (a checker
fails the game for it). Every enemy kind needs its own `enemies.<kind>`. `kit/art_base.js` has helpers: `Forge.draw.roundRect`,
`Forge.draw.eyes`; the starter's `art.js` lists every piece and what each `thing` holds.

| function | draws | thing has |
|---|---|---|
| `backdrop(ctx, level, env)` | the whole background (fill 960x540, parallax with `Forge.Cam.x/y`) | `level.theme`, `level.seed`, `level.w`, `level.h` |
| `solid(ctx, rect, env)` | a block/platform | `x y w h`, `kind`: `'tile'` (merged `#`), `'oneway'`, `'mover'`, `'wall'`, or your platform's `kind` |
| `hazard(ctx, rect, env)` | spikes | `x y w h hang` |
| `player(ctx, p, env)` | the hero, standing at `p.x + p.w/2, p.y + p.h` | `x y w h face (1/-1) vx vy onGround sx sy (squash) runPhase invuln hurtT attackT ATK_TIME dashT blink animT trail[] scarf[] groundY dead` |
| `enemies: { kind: fn }` | one enemy kind (also reachable by behaviour name) | `x y w h dir hp state ('wind','attack','stun',...) hurtT anim chargeT CHARGE_TIME fuse def` |
| `boss(ctx, b, env)` | the boss | `x y w h face phase state hurtT exposed hittable data` plus any field your `animate` sets |
| `pickup(ctx, pk, env)` | coin or heal | `x y kind seed` |
| `checkpoint(ctx, c, env)` / `exit(ctx, ex, env)` | those props (`exit` is drawn about 30 px above `ex.y`) | `x y active` / `x y open` |
| `projectile`, `wave`, `pillar`, `debris` | boss and enemy attacks | `x y ...` |
| `heart(ctx, x, y, on, low, env)`, `coinIcon(ctx, x, y, env)` | HUD pieces | |
| `titleHero(ctx, env)` | optional: art on the title screen | |
| `prepare(level)` | optional: build caches when a level starts | |

The player is drawn with a rim light (a soft glow, set by `config.rim`) so it stays readable on any background: draw the
player with solid fills and it will work; no extra code.

## 6. Run it, check it, ship it

- Open `game/index.html`. `window.__game.warnings` lists level mistakes (no `P`, unknown letter, unknown enemy kind);
  `window.__game.errors` must stay empty.
- Test hooks (`../CONTRACT.md`): `__game.test.goto(n)` (0-based), `test.toBoss()`, `test.title()`, `test.pressStart()`,
  plus `test.place(x, y)` (player centre-x, feet-y) and `test.spawn(kind, x, y)` for tests. `__game.cheats.god(true)`.
- Checks: `python -m pytest -q tests/test_forge_side.py`.
- Player bot: `python evals/bench/playbot.py mygame --genre side`.
- Release: `python kits/side/tools/release.py mygame` makes screenshots, a 616x353 capsule, a store page and a zip with the
  kit bundled in (and proves the zip runs from a temp folder).

## 7. Common mistakes

- Level without a `P` or (when not a boss level) without an `X`: see `__game.warnings`.
- Two or more `boss: true` levels: the last one gets the boss. A boss level needs `Forge.content.boss`.
- Enemy letters that are not in `legend`.
- A pit more than 3 tiles wide with no `=` platform over it.
- Content scripts loaded before the kit scripts.
