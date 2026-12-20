# The Forge game contract: `window.__game`

Every Forge game exposes this object, so the studio's checkers (`evals/bench/playbot.py`, the level checker and the feel lab) can read and test any game the same way. Fields are live: read them at any time. Positions are in world pixels, and y grows downward.

```js
window.__game = {
  version,                 // "forge-side 0.1" (kit and version)
  state,                   // "title" | "menu" | "story" | "playing" | "paused" | "levelclear" | "upgrade" | "gameover" | "victory"
  level, levelCount, levelName,
  player: { x, y, w, h, vx, vy, hp, maxHp, onGround, facing, dead },
  enemies: [ { id, kind, x, y, w, h, hp, maxHp, dead } ],   // the live ones; never NaN
  boss: null | { name, x, y, w, h, hp, maxHp, phase, hittable, dead },
  camera: { x, y, w, h },
  stats: { kills, deaths, score, time, checkpoints, levelsDone },
  errors: [],              // runtime errors the game caught (should stay empty)
  feel: { ... },           // the tunable feel numbers (see below); writable, applied at once

  // moving only: a tester may use these, a checker never needs more
  test: {
    goto(level),           // start a level at its beginning
    toBoss(),              // start the boss level at the arena's entrance, boss asleep until approached
    title(),               // back to the title
    pressStart(),          // what Enter does on the current screen
  },
  // never used by any checker; for humans only
  cheats: { god(on), kill(), win(), setHp(n) },
}
```

## Rules the kit keeps (each one a bug a judge found in a real build)

1. **Entities never hold NaN or Infinity.** The kit checks positions and health every frame in debug builds and puts any bad entity into `errors`. (Gloamwick's `rand(10)` gave NaN enemies that couldn't be hit.)
2. **One swing hits each target once, and the next swing hits again.** Hit sets belong to the attack, never to the enemy. (In S7 every enemy could be hit only once, ever.)
3. **Fades and transitions always finish**, on a timer the kit owns. (S9's fade-in never decremented, so the screen stayed black.)
4. **Text is drawn once**, at the logical resolution, and the canvas is scaled with CSS. (In Inkblade every title was doubled and offset.)
5. **A boss is always reachable and hittable** by the player's ordinary attack, standing or jumping, during its hittable windows, and every window lasts at least 1.5 s. (Emberwick's boss could never be hurt, Emberfox's never woke up, and Inkblade's hovered out of reach.)
6. **The player stays readable:** the kit draws a rim light so the player keeps a minimum contrast against any background. (Most builds were too dark.)
7. **Every screen can be reached and left with the keyboard alone.**

## Feel numbers (`feel`)

The feel lab sweeps these to tune a game automatically, and a game may override any of them in `content/config.js`.

`gravity, runSpeed, accel, decel, airControl, jumpVel, jumpCut, coyoteMs, bufferMs, dashSpeed, dashMs, attackMs, attackReach, hitstopMs, shake, knockback, invulnMs, enemySpeedMul, enemyHpMul, bossHpMul`

## The top-down kit's version of the contract (`forge-topdown`)

Same object, same seven rules; what differs (the rooms are single screens of 960x540, so there is no scrolling and `x, y` is an entity's **centre**):

```js
window.__game = {
  version,                 // "forge-topdown 0.1"
  state,                   // "title" | "menu" | "playing" | "paused" | "upgrade" | "gameover" | "victory"
  floor, floorCount, floorName,       // (level, levelCount, levelName are the same numbers)
  roomIndex,
  room: { id, gx, gy, kind, cleared, locked, wave, waves, enemiesLeft, doors: { n, s, e, w -> open? }, exit, bounds, rooms },
  player: { x, y, w, h, vx, vy, hp, maxHp, facing, aim, dashing, invuln, dead },
  enemies: [ { id, kind, x, y, w, h, hp, maxHp, dead, spawning } ],      // the live ones; never NaN
  boss: null | { name, x, y, w, h, hp, maxHp, phase, hittable, dead },
  camera: { x, y, w, h },
  stats: { kills, deaths, score, time, roomsCleared, floorsDone, gold },
  errors: [], warnings: [], feel: { ... },
  test: { goto(floor), toBoss(), title(), pressStart(), place(x, y), spawn(kind, x, y) },   // the boss is on screen at once, in its intro
  cheats: { god(on), kill(), win(), setHp(n) },                                              // never used by any checker
}
```

Rule 1 in the kit: every frame each entity's numbers are checked; a bad one is reported through `Forge.err` first and then repaired, and the kit's `clamp` reports too.
Rule 2: each bolt owns its hit set. Rule 3: room changes, floor changes and every fade run on the kit's own clock. Rule 5: the boss is reachable in its room,
its intro and phase changes are at most 1.5 s unhittable, and each is followed by at least 1.5 s hittable. Rule 7: Enter, arrows or W/S, 1 2 3 and Esc reach and leave every screen.
`feel` numbers: `moveSpeed accel decel dashSpeed dashMs dashCdMs dashInvulnMs attackMs attackReach boltSpeed aimAssist hitstopMs shake knockback invulnMs enemySpeedMul enemyHpMul bossHpMul enemyShotMul`.
