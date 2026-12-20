# Forge top-down kit (v0.1): make a whole action roguelite by writing only content

The kit in `kit/` is a finished top-down action roguelite: it runs the loop, reads the keys and the mouse, moves the player,
makes floors out of room templates, locks the doors until a room is clear, runs the enemies and a boss, shows every menu,
plays sound, saves, and exposes the test hooks in `../CONTRACT.md`.
You write a few small files that say what the game **is**: its name and colours, how things look, the enemies, the rooms and
floors, the boss and the upgrades. You never touch `kit/`.

Two finished games are in `examples/`, and a starter to begin from:
- **`starter/game/`** is where a new game starts (the studio copies it into your project as `game/`). It runs at once, with Tiny
  Crypt's rooms, enemies and boss as placeholders and an **empty art file**: replace the content, and draw every piece of art.
- `examples/tinycrypt/` is the small one (2 floors, a simple one-phase boss): read it to see how things are done, don't copy it.
- `examples/glowmoth/` is a big one (4 floors, 8 enemy kinds, its own room templates, art, music and upgrades, dark floors, a 3-phase boss).

## 1. The folder

```
mygame/
  game/
    index.html            loads the kit, then your content (copy it from tinycrypt and change the <title>)
    content/
      config.js           title, palette, feel, player, texts, music
      art.js              ALL the drawing: the kit draws no art of its own
      enemies.js          the enemy kinds, as data
      rooms.js            room templates and the floors (which enemies, how many rooms, which floor has the boss)
      boss.js             the boss: phases and attacks, as data
      upgrades.js         the upgrades offered between floors (optional: the kit has ten)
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
<script src="content/config.js"></script>      <script src="content/art.js"></script>
<script src="content/enemies.js"></script>     <script src="content/rooms.js"></script>
<script src="content/boss.js"></script>        <script src="content/upgrades.js"></script>
</body></html>
```

Fix the `../../../kit/` part so it points at the real `kit/` folder. The game starts by itself when the page has loaded.
Open `index.html` by double-clicking it (file://); no server. Plain scripts, no modules.

Every content file starts with `"use strict";` and fills one slot on `Forge.content`:

| slot | file | what it is |
|---|---|---|
| `Forge.content.config` | config.js | an object |
| `Forge.content.art` | art.js | an object of draw functions |
| `Forge.content.enemies` | enemies.js | `{ kindName: {...} }` |
| `Forge.content.rooms` | rooms.js | an array of room templates (the kit adds eight of its own) |
| `Forge.content.floors` | rooms.js | an array of floor objects (needs one with `boss: true`, the last) |
| `Forge.content.boss` | boss.js | the boss object |
| `Forge.content.upgrades` | upgrades.js | an array of upgrades (empty or missing: the kit's ten) |

## 2. What the kit does for you

Loop with a fixed 60 Hz step; keyboard input with rebinding, and the mouse; walk, aim and shoot (aim with the arrow keys or
the mouse, with keyboard aim assist), dash with a short invulnerable window; hit-stop, knockback, screen shake and particles;
procedural sound and music (no files); saving (volume, shake, key bindings, best run); rooms joined by doors that lock until
the room is cleared; floors made from room templates with a seeded RNG (every doorway is guaranteed open and nothing is sealed
off); a minimap; six enemy behaviours; projectiles; pickups (health, gold, an upgrade pedestal); a boss with phases; an upgrade
choice (1 of 3) between floors, with a reroll and a heart to buy with gold; and the screens: title, settings (volume, shake,
**key remapping**), how to play, pause, upgrade choice, game over with run stats, victory. All screens work with the keyboard
(arrows or W/S move, Enter or Space confirm, Esc goes back, 1 2 3 pick an upgrade). Fades always finish. It guards against
NaN (and reports it first), draws at 960x540 and scales with CSS, draws a rim light on the player, and publishes
`window.__game` for testers. You do not write any of that.

**The first room is always fair.** The first room of a run is a small fight (`config.firstRoomEnemies`, default 3 spawn
entries) with the weakest enemies of floor 1: no charger, no turret, never on top of the player, and a few seconds to
learn the controls. Mark an enemy `first: false` to keep it out of that room.

**The world is one screen.** A room is 32 x 18 tiles of 30 px = exactly 960x540. Positions are world pixels (= canvas
pixels) and an entity's `x, y` is its **centre**; `y` grows downward. There is no scrolling.

## 3. config.js

```js
Forge.content.config = {
  id: 'mygame',                    // save-file name; keep it unique
  title: 'MY GAME',                // big title text
  subtitle: 'a short tagline',     // under the title (also called tagline)
  footer: 'small line at the bottom of the title screen',
  palette: {                       // any colour you leave out has a default; all are '#rrggbb'
    floor: '#262f44', floorAlt: '#2b3550',                      // checkerboard floor
    wall: '#4a5878', wallTop: '#6c7ea6', wallDark: '#1a2236',   // walls
    accent: '#7dffd8', accent2: '#ffd9a0',                      // UI colours
    text: '#c8d8e4', ink: '#fff6dd', textDim: 'rgba(160,190,205,0.6)', panel: 'rgba(2,6,10,0.72)',
    title: ['#fffdf3', '#ffd9a0', '#ff9d5c'], titleGlow: 'rgba(255,170,90,0.75)',   // title gradient, top to bottom
    player: '#ffd166', enemy: '#c0507a', boss: '#a03060', coin: '#ffe08a', heal: '#ff7aa8',
    bolt: '#ffe9a0', enemyBolt: '#ff7a8a',                      // your shots and theirs
    door: '#7dffd8', doorLocked: '#ff6b6b', hazard: '#ff6b6b', danger: '#ff8a9c', rim: '#ffffff',
    bossBar: ['#ff3b6b', '#ff85b8', '#ffd166']
  },
  feel: { moveSpeed: 230 },                    // override any FEEL number (list below)
  player: { w: 22, h: 22, maxHp: 5, damage: 1 },   // the starting stats
  abilities: { dash: true },                   // false removes the dash (and hides it everywhere)
  controls: { dash: ['Space'] },               // optional default keys, see the list below
  goldDropChance: 0.4,                         // chance a dead enemy drops gold
  heartDropChance: 0.06,                       // chance a dead enemy drops a heart when the player is hurt
  firstRoomEnemies: 3,                         // how many spawn entries the first room has
  firstRoomFight: true,                        // false: the run starts in an empty room
  defaultRooms: true,                          // false: use only the templates in rooms.js, not the kit's eight
  seed: 0,                                     // a number fixes every run's floors (for testing); 0 = a new seed each run
  vignette: 0.5, scanlines: 0,                 // 0 turns them off
  rim: { on: true, color: '#ffffff', blur: 8 },
  lowHealthPulse: true,
  darkColor: 'rgba(1,3,9,',                    // the colour (open rgba) used by floors that have `dark`
  text: {                                      // every one optional
    start: 'START RUN', settings: 'SETTINGS', howto: 'HOW TO PLAY', paused: 'PAUSED',
    gameOver: 'GAME OVER', gameOverSub: '', victory: 'YOU WIN', victorySub: '',
    roomClear: 'ROOM CLEAR', floorWord: 'FLOOR', roomWord: 'ROOM', enemiesWord: 'ENEMIES', score: 'SCORE',
    exitHint: 'THE DOORS ARE OPEN', portalHint: 'STEP INTO THE LIGHT', upgradeTitle: 'CHOOSE AN UPGRADE', upgradeSub: 'floor cleared  -  pick one',
    hint: 'a line shown at the start of the first floor (default: the keys)', dashHelp: 'what dash says on the how-to screen'
  },
  statRows: function (stats) { return [['ROOMS', stats.roomsCleared], ['KILLS', stats.kills]]; },   // optional: the rows of the game-over and victory screens (stats: score gold kills time deaths roomsCleared floorsDone)
  howto: [['GOLD', 'extra how-to-play line']], howtoNotes: ['A line of advice.'],
  thanks: 'a line at the bottom of the victory screen',
  music: { cave: { bpm: 100, root: 49, scale: [0, 2, 3, 7, 8], pad: 'sawtooth', arp: [0, 3, 2, 4], drums: 1 } },   // see below
  sfx: { shoot: function (A) { A.tone({ f: 300, f2: 640, dur: 0.15, type: 'triangle', gain: 0.2 }); } }
};
```

**Feel numbers** (`config.feel`, and live in `window.__game.feel`; writable, applied at once):
`moveSpeed` (215 px/s), `accel` (2600), `decel` (3000), `dashSpeed` (600), `dashMs` (150), `dashCdMs` (650), `dashInvulnMs` (220),
`attackMs` (240: time between shots), `attackReach` (380: how far a bolt flies), `boltSpeed` (620),
`aimAssist` (0.5 radians: keyboard aim snaps to an enemy within this cone; 0 turns it off), `hitstopMs` (55), `shake` (1),
`knockback` (1), `invulnMs` (1000), `enemySpeedMul` (1), `enemyHpMul` (1), `bossHpMul` (1), `enemyShotMul` (1: enemy bullet speed).

**Controls**: actions are `left right up down aimLeft aimRight aimUp aimDown attack dash pause`. Defaults: WASD move, arrows
aim **and shoot**, `attack` = J or X (shoots at the mouse, or toward the nearest enemy when the mouse is not in use), Shift or
Space dash, Esc or P pause. The mouse aims at the pointer and the left button shoots. Key names are `KeyboardEvent.code`
values (`'KeyJ'`, `'Space'`, `'ShiftLeft'`). The settings screen lets the player rebind every action.

**Music**: a floor's `music` names a track. Built-in tracks: `title`, `play` (the default), `boss`, `win`. Add your own under
`config.music` (fields: `bpm`, `root` = base note in Hz, `scale` = semitone steps, `pad` = oscillator type, `arp` = scale
indices, `drums` 0/1/2). The boss fight plays `boss` (override it by defining `config.music.boss`).

## 4. enemies.js

```js
Forge.content.enemies = {
  skull: { behavior: 'chaser', w: 24, h: 24, hp: 3, speed: 80, score: 10, color: '#e8e0d0' },
  ...
};
```

Every enemy has `behavior` (below), and may set `w`, `h` (size in px, centred on `x, y`), `hp`, `speed`, `dmg` (contact damage,
default 1; 0 = harmless to touch), `score`, `kb` (knockback), `cost` (how much of a room's budget it takes, default per
behaviour), `first: false` (never in the first room), `color` (the default art uses it). The rest depends on the behaviour;
the defaults are in `kit/actors.js`. A new enemy spawns with a short warm-up (it flickers, cannot hurt, can be hit).

| behavior | does | extra fields (default) |
|---|---|---|
| `chaser` | walks straight at the player | none |
| `shooter` | keeps a distance (`near`..`far`), strafes, aims for `chargeS` (a visible line), then fires where it aimed | `near` 170, `far` 300, `coolS` [1.5, 2.3] (seconds between shots, a number or `[min, max]`), `chargeS` 0.7, `shot: { speed 210, count 1, spread 0.28, life 2.8, dmg 1, size 6, color }`, `count`/`spread` also read from the enemy itself |
| `charger` | walks toward the player; when near it winds up (a yellow line, `windS`), charges in a straight line, and is **stunned** after (`recoverS`, it takes double damage then) | `sight` 340, `windS` 0.6, `chargeSpeed` 430, `chargeS` 0.55, `recoverS` 0.9, `coolS` 1.2 |
| `turret` | never moves; every `coolS` it aims for `chargeS`, then fires a `pattern` | `pattern`: `'aim'` (shots at the player), `'ring'` (`count` bullets all round), `'spiral'` (a turning 3-arm spray; `rotate` rad/s); `count`, `spread`, `chargeS` 0.6, `coolS`, `shot` as above |
| `swarm` | small and quick, weaves toward the player; spawns as a group | `group` (how many appear at one spawn point, default 4), `wobble` 1 |
| `splitter` | slow and big; when it dies it breaks into pieces | `split: { n: 2, kind: null }`: `kind` names an enemy to spawn, or `null` for three-quarter-size copies of itself (which do not split again) |

Old names work too: `walker` = chaser, `flyer` and `hopper` = swarm, `blob` = splitter.

## 5. rooms.js

### Room templates

```js
Forge.content.rooms = [
  { name: 'crates', tags: ['combat', 'exit'], weight: 1, grid: [ '32 characters x 18 rows', ... ] }
];
```

`grid` is 18 strings of 32 characters (short rows are padded with floor; a space is floor). You draw only the inside: the kit
stamps the outer wall and cuts the doors, **clears a lane in front of each door**, and turns anything the player cannot reach
into wall (so no enemy spawns in a pocket). A grid may also be made by code: see `examples/glowmoth/game/content/rooms.js`.

| char | meaning |
|---|---|
| `#` | wall block (stops the player, enemies, bolts and bullets) |
| `.` | floor |
| `x` | spikes (hurt the player on touch) |
| `S` | an enemy spawn point: a combat room spawns its enemies here first, then on random open floor far from the doors |
| `B` | where the boss starts (boss rooms; default: the upper middle) |

`tags` say where a template may be used: `'start'` (the first room of a floor), `'combat'`, `'exit'` (the room with the portal to
the next floor), `'reward'` (the heart and upgrade room), `'boss'`. No tags = `['combat', 'exit']`. `weight` makes one more likely.
The kit's own eight templates (`open pillars cross corners ring columns halves arena`) are used as well unless
`config.defaultRooms` is `false`. A tag with no template falls back to any combat room (and says so in `__game.warnings`).

### Floors

```js
Forge.content.floors = [
  { name: 'THE CELLAR', intro: 'one line',          // shown as a banner at the start
    rooms: 5,              // number of rooms: the start, the exit (or boss) room, and the rest (at least 2, or 3 on a boss floor)
    enemies: ['skull', { kind: 'ram', weight: 0.5, cost: 2 }],   // the kinds this floor uses; weight = how often; cost = budget each
    budget: [3, 5],        // enemy budget per room, [least, most]; costs add up to it, and deeper rooms get a bit more
    waves: 1,              // 2 or more: the room spawns the next wave when you clear one (the doors stay shut)
    reward: true,          // false: no reward room on this floor
    dark: 0.4,             // 0..0.9: the floor is dim, with light around the player, bolts, pickups, enemies and doors
    music: 'play',         // track name
    theme: { floor: '#..', floorAlt: '#..', wall: '#..', wallTop: '#..', wallDark: '#..', accent: '#..' },   // overrides the palette on this floor
    boss: false },         // true on the LAST floor: its last room holds the boss
  ...
];
```

Floors are built from a seed when the floor starts, so a run is different each time, and `config.seed` fixes it. The rooms lie
on a small grid and every room has a door toward each neighbour. The first room of the first floor is the fair fight described
above; the first room of every other floor is empty. A room with a door open shows it as a glowing gap. Doors **lock** a moment after
the player steps well inside a room that still has enemies (or a boss), and **open** the instant the last enemy dies.
The exit room shows a glowing portal when cleared; stepping into it ends the floor and offers an upgrade. A boss floor
(`boss: true`) ends in the boss room: when the boss dies and it is the last floor, the run is won.

## 6. boss.js

```js
Forge.content.boss = {
  name: 'THE LAMPMOTHER', w: 110, h: 100, hp: 110, color: '#ffc860', score: 2500,
  move: 'chase',         // between attacks: 'chase' (walk toward the player until `keep` px away, back off if too close), 'orbit' (circle), 'still'
  speed: 50, keep: 190,
  contactDmg: 1,         // touching the boss hurts
  introS: 1.3,           // seconds unhittable while it appears (never more than 1.5)
  phaseS: 1.3,           // seconds unhittable when a new phase begins (never more than 1.5)
  phases: [
    { below: 1.01, cool: [1.2, 1.8], attacks: ['fan', 'flare'] },              // used while hp fraction <= below (the last one that applies wins)
    { below: 0.66, cool: [1.0, 1.5], attacks: ['fan', 'spiral'], speed: 62,    // `speed` and `move` may change per phase
      summon: { kinds: ['wisp', 'mite'], n: 2 } }                              // enemies that appear when this phase begins
  ],
  attacks: {                                                                   // picked at random from the phase's `attacks`; cool = pause between attacks
    fan: { dur: 1.8, sfx: 'roar', events: [ { at: 0.4, do: 'shoot', aim: 'player', count: 3, spread: 0.28, speed: 210,
                                              repeat: { n: 2, every: 0.45 } } ] },
    rush: { dur: 2.6, faceUntil: 0.9, move: { from: 0.9, to: 1.9, speed: 430 } }   // dash toward where the player was; a wall stops it (shake)
  }
};
```

An attack has `dur` (seconds), optional `sfx`, `faceUntil` (turns toward the player until then), `move: { from, to, speed, aim }`
(a straight dash; `aim` is `'player'` or an angle), `invuln: [from, to]` (the boss is unhittable then, **only if it has been
hittable for 1.5 s first**), and a list of `events`. An event has `at` (seconds into the attack), `do`, and:

- `do: 'shoot'`: bullets. `aim` (`'player'` or an angle), `count`, `spread` (radians between bullets), `speed`, `size`, `dmg`, `life`, `color`, `rot` (turn per repeat).
- `do: 'ring'` (or `'spiral'`): bullets spread evenly all round. `count`, `speed`, `offset`, `rot` (turn per repeat, makes a spiral), `aim: 'player'` (start toward the player).
- `do: 'slam'`: telegraphed blasts (a red circle grows, then it hurts everything inside once). `target` (`'player'`, `'random'`, `'self'` or `{ x, y }`), `n`, `scatter`, `r` (radius), `delay` (seconds of warning, default 0.8), `stagger`, `dmg`.
- `do: 'summon'`: enemies. `kinds` (array of enemy kinds), `n`. Never more than 9 alive.
- anything with `sfx`, `shake`, `flash` or `stop` (hit-stop seconds) also does that.
- `minPhase` limits an event to later phases; `repeat: { n, every }` repeats it.

Numbers can grow with the phase: `count: 3, countPerPhase: 1` or `countByPhase: [3, 4, 6]` (works for `n, count, speed, r, dur`).

**The kit keeps the boss fair** (rule 5). It is always reachable (it moves with the walls, never leaves the room), it is hittable by the
ordinary shot, every unhittable stretch (the intro, a phase change, an `invuln` window) is followed by at least 1.5 s hittable,
and a new phase never starts before that. A shot that hits it while it is unhittable rings off. Its health bar, the
phase marks on the bar, the death and the win flow are done for you. The boss has one round hit box (the larger of `w`, `h`).

## 7. upgrades.js

```js
Forge.content.upgrades = [
  { id: 'spark', name: 'BRIGHTER SPARK', desc: '+1 damage', rarity: 'common', max: 3, color: '#fff2a8',
    effect: { damage: '+1' } },
  { id: 'nectar', name: 'NECTAR', desc: 'x', effect: { maxHp: '+1' }, apply: function (player, stats) { /* anything else */ } }
];
```

`effect` changes the player's stats. A number or `'+n'` adds, `'*1.25'` multiplies, `'=3'` sets. The stats: `damage` (per bolt),
`rate` (shots per second multiplier), `range` (bolt distance multiplier), `shots` (bolts per shot), `pierce` (enemies a bolt
passes through), `size` (bolt size multiplier), `speed` (move speed multiplier), `magnet` (px: gold and hearts fly to the
player), `dashCd` (dash wait multiplier). Two more keys: `maxHp` (adds to max health and heals the same) and `heal` (health now).
`apply(player, stats)` may do anything else. `rarity: 'rare'` makes it offered a third as often; `max` is how many times it may be
taken (default 3). Three different ones are offered between floors; a reroll costs 5 gold (+3 each time) and 2 health costs 8.
A pedestal in a reward room gives a random one at once.

## 8. art.js

Every function is `(ctx, thing, env)`; `ctx` is the 2D canvas context in world pixels, `env.t` is the clock in seconds,
`env.theme` the floor's `theme`, `env.room` the room, `env.pal(name)` a palette colour. Helpers you may use: `clamp lerp rgba(hex, a)
mixHex(a, b, t) hash1 hash2 makeRNG(seed) offscreen(w, h) txt(ctx, str, x, y, opts)`. Draw everything inside `ctx.save() / ctx.restore()`
and never throw (an error is caught, reported in `__game.errors`, and the picture is skipped). **The kit has no default art.** A piece
you leave out is drawn as a magenta box saying `ART: <name>`, and `window.__game.errors` gets `art.<name> is missing` the first time it
shows (a checker fails the game for it). Every enemy kind needs its own `enemies.<kind>`; the floor needs `backdrop` or `tile`; every
upgrade needs `upgradeIcons.<id>` or the game needs a general `upgradeIcon`. `kit/art_base.js` has helpers: `Forge.draw.disc`, `roundRect`,
`eyes`, `telegraph`; the starter's `art.js` lists every piece and what each `thing` holds. Things are drawn around their **centre** `x, y`.

| function | draws | thing has |
|---|---|---|
| `tile(ctx, kind, x, y, s, env, room)` | the floor (this or `backdrop`): one floor or wall tile, `kind` is `'floor'` or `'wall'` (cached when the room starts) | `x y` top-left, `s` = 30 |
| `backdrop(ctx, room, env)` | the floor (this or `tile`), the whole room, every frame (keep it light) | `room.tiles` |
| `spikes(ctx, r, env)` | a spike tile | `x y w h` (top-left) |
| `door(ctx, d, env)` | a door (two tiles) | `dir` (`'n' 's' 'e' 'w'`), `tiles` (`[[gx, gy], [gx, gy]]`), `open`, `locked` |
| `portal(ctx, p, env)` | the exit portal | `x y r t` |
| `zone(ctx, z, env)` | a boss blast warning | `x y r t delay blown` |
| `player(ctx, p, env)` | the hero | `x y w h aim (angle) vx vy hurtT shootT dashT animT` |
| `enemies: { kind: fn }` | one enemy kind (also reachable by behaviour name) | `x y w h face (angle) state ('spawn','idle','aim','wind','charge','stun') stateT hurtT t def hp maxHp` |
| `boss(ctx, b, env)` | the boss | `x y w h face phase state hittable hurtT t stateT dead color` |
| `bolt`, `bullet` | your shots and theirs | `x y ang size` / `x y r col` |
| `pickup(ctx, k, env)` | gold, heart or upgrade pedestal | `x y kind t seed` |
| `heart(ctx, x, y, on, low, env)`, `coinIcon(ctx, x, y, env)` | HUD pieces | |
| `upgradeIcon(ctx, up, x, y, env)` | a card picture; or `upgradeIcons: { id: fn }` for one upgrade | `id name color` |
| `titleHero(ctx, env)` | optional: art on the title screen (default: the player, big) | |
| `prepare(room)` | optional: build caches when a room starts | |

The player is drawn with a rim light (a glow, set by `config.rim`) so it stays readable on any floor: draw the player with solid
fills and it will work; no extra code.

## 9. Run it, check it, ship it

- Open `game/index.html`. `window.__game.warnings` lists mistakes in the content (an unknown enemy kind, a floor with no enemies,
  no boss floor); `window.__game.errors` must stay empty.
- Test hooks (`../CONTRACT.md`): `__game.test.goto(n)` (0-based floor, starts a new run there), `test.toBoss()`, `test.title()`,
  `test.pressStart()`, plus `test.place(x, y)` (player centre) and `test.spawn(kind, x, y)`. `__game.cheats.god(true)`.
- Checks: `python -m pytest -q tests/test_kit_topdown.py`.
- Player bot: `python evals/bench/playbot.py mygame --genre topdown`.
- Release: `python kits/topdown/tools/release.py mygame` makes screenshots, a 616x353 capsule, a store page and a zip with the
  kit bundled in (and proves the zip runs from a temp folder).

## 10. Common mistakes

- A floor whose `enemies` names a kind that is not in `enemies.js` (see `__game.warnings`).
- No `boss: true` floor, or the boss floor not last: the run never ends.
- A template grid with the wrong width: pad it to 32 characters or let it be padded; rows beyond 18 are ignored.
- Making enemies that move faster than the player (`moveSpeed` 215) with big contact damage: the first rooms must be fair.
- Content scripts loaded before the kit scripts.
- Writing to `kit/`.
