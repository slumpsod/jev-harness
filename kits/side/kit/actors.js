/* ============================================================
   FORGE side kit - actors.js
   Player controller, enemy behaviours (walker, flyer, shooter,
   charger, hopper), projectiles, pickups, combat.
   Every feel number comes from Forge.FEEL.
   Ported from Sporelight's actors.js and generalised.
   ============================================================ */
"use strict";

Forge.cfg = function (key, dflt) {
  var c = Forge.content.config || {};
  return c[key] === undefined ? dflt : c[key];
};

// Defaults for each enemy behaviour. content/levels.js enemy data is merged over these.
Forge.BEHAVIOURS = {
  walker:  { w: 30, h: 26, hp: 2, speed: 50, dmg: 1, score: 15, kb: 170, ledge: true },
  flyer:   { w: 26, h: 26, hp: 1, speed: 74, dmg: 1, score: 20, kb: 150, sense: 240, fly: true },
  shooter: { w: 30, h: 44, hp: 3, speed: 0, dmg: 0, score: 30, kb: 120, chargeS: 1.15, range: 440, rangeY: 240,
             muzzle: { x: 10, y: 12 }, shot: { speed: 285, g: 120, life: 3.2, dmg: 1, size: 6 } },
  charger: { w: 34, h: 28, hp: 3, speed: 55, dmg: 1, score: 25, kb: 190, sight: 300, sightY: 70, windS: 0.42,
             chargeSpeed: 250, chargeS: 0.6, recoverS: 0.45, stunS: 0 },
  hopper:  { w: 22, h: 22, hp: 1, speed: 0, dmg: 1, score: 15, kb: 130, hopS: [0.7, 1.2], hopVy: 400, hopVx: 130, explode: null }
};

Forge.enemyDef = function (kind) {
  var raw = Forge.content.enemies[kind];
  if (!raw) return null;
  if (raw._def) return raw._def;
  var b = Forge.BEHAVIOURS[raw.behavior || raw.behaviour] || Forge.BEHAVIOURS.walker, d = {}, k;
  for (k in b) d[k] = b[k];
  for (k in raw) if (k !== '_def') d[k] = raw[k];
  d.behavior = raw.behavior || raw.behaviour || 'walker';
  d.kind = kind;
  raw._def = d;
  return d;
};

// colours used for effects: from the level's theme object when it has them, else from the palette
Forge.fxCol = function (level) {
  var th = (level && level.theme) || {};
  return {
    glow: th.glow || Forge.pal('accent'), glow2: th.glow2 || Forge.pal('accent2'), crust: th.crust || Forge.pal('crust'),
    rock: th.rock || Forge.pal('ground'), rockLit: th.rockLit || Forge.pal('groundLight'), accent: th.accent || Forge.pal('coin')
  };
};

Forge.Actors = {
  player: null, enemies: [], bolts: [], waves: [], pillars: [], debris: [], boss: null,
  level: null, time: 0, nextId: 1, C: null,

  reset: function (level) {
    this.level = level;
    this.C = Forge.fxCol(level);
    this.enemies = []; this.bolts = []; this.waves = []; this.pillars = []; this.debris = [];
    this.boss = null; this.time = 0;
    Forge.FX.clear();
    this.player = this.makePlayer(level.spawn.x, level.spawn.y);
    for (var i = 0; i < level.enemyDefs.length; i++) {
      var d = level.enemyDefs[i];
      this.spawnEnemy(d.kind, d.x, d.y);
    }
    if (level.boss && Forge.content.boss) this.boss = Forge.Boss.make(level, Forge.content.boss);
  },

  makePlayer: function (cx, feetY) {
    var pc = Forge.cfg('player', {});
    var w = num(pc.w, 26), h = num(pc.h, 38), mhp = num(pc.maxHp, 5);
    return {
      x: cx - w / 2, y: feetY - h, w: w, h: h, vx: 0, vy: 0, face: 1, onGround: false, groundY: undefined,
      coyote: 0, buf: 0, dashT: 0, dashCd: 0, dashDir: 1, canDash: true,
      attackT: 0, attackCd: 0, attack: null, ATK_TIME: Forge.FEEL.attackMs / 1000,
      hp: mhp, maxHp: mhp, invuln: 0, hurtT: 0, dead: false, deadT: 0,
      sx: 1, sy: 1, runPhase: 0, animT: 0, blinkT: rnd(1, 4), blink: false,
      scarf: [], trail: [], landT: 0, ride: null, kills: 0,
      spawnX: cx - w / 2, spawnY: feetY - h
    };
  },

  // Create one enemy. (cx, feetY) is the bottom-centre of its body. Returns the enemy.
  spawnEnemy: function (kind, cx, feetY, opts) {
    var d = Forge.enemyDef(kind);
    if (!d) { Forge.err('unknown enemy kind ' + kind); return null; }
    var F = Forge.FEEL;
    var hp = Math.max(1, Math.ceil(d.hp * num(F.enemyHpMul, 1)));
    var e = {
      id: this.nextId++, kind: kind, type: kind, def: d, behavior: d.behavior,
      x: cx - d.w / 2, y: feetY - d.h, w: d.w, h: d.h, vx: 0, vy: 0, hp: hp, maxHp: hp, dir: -1,
      state: 'patrol', t: rnd(0, 3), anim: rnd(0, 6), hurtT: 0, dead: false, deadT: 0, onGround: false,
      chargeT: 0, CHARGE_TIME: d.chargeS || 1, cool: rnd(0.5, 1.6), fuse: 0, stunT: 0, kbT: 0, spawnT: 0.35,
      home: cx, ph: rnd(0, 6.28), hopT: undefined, lastGood: null
    };
    if (opts) for (var k in opts) e[k] = opts[k];
    this.enemies.push(e);
    return e;
  },

  // ---------------------------------------------------------------- update
  update: function (dt) {
    this.time += dt;
    var L = this.level;
    Forge.World.updateMovers(L, dt);
    var p = this.player;
    if (p && p.ride && !p.dead) { p.x += num(p.ride.dx); p.y += num(p.ride.dy); }
    this.updatePlayer(dt);
    for (var i = 0; i < this.enemies.length; i++) this.updateEnemy(this.enemies[i], dt);
    if (this.boss) Forge.Boss.update(this.boss, dt);
    this.updateBolts(dt); this.updateWaves(dt); this.updatePillars(dt); this.updateDebris(dt);
    this.updatePickups(dt);
    // remove the dead (after everything that might reference them this step)
    if (this.enemies.length) {
      var live = [];
      for (i = 0; i < this.enemies.length; i++) if (!this.enemies[i].dead) live.push(this.enemies[i]);
      this.enemies = live;
    }
    this.guard();
  },

  // Rule 1: entities never hold NaN or Infinity. Anything that does is reported, then repaired or removed.
  guard: function () {
    var F = ['x', 'y', 'w', 'h', 'vx', 'vy', 'hp'], i, j;
    var bad = function (o) { for (var k = 0; k < F.length; k++) if (o[F[k]] !== undefined && !isFinite(o[F[k]])) return F[k]; return null; };
    var p = this.player, f;
    if (p) {
      if ((f = bad(p))) {
        Forge.err('player.' + f + ' was not a number');
        if (p.lastGood) { for (var k in p.lastGood) p[k] = p.lastGood[k]; } else { p.x = p.spawnX; p.y = p.spawnY; p.vx = p.vy = 0; p.hp = p.maxHp; }
      } else p.lastGood = { x: p.x, y: p.y, vx: p.vx, vy: p.vy, hp: p.hp };
    }
    for (i = this.enemies.length - 1; i >= 0; i--) {
      var e = this.enemies[i];
      if ((f = bad(e))) { Forge.err('enemy ' + e.kind + '.' + f + ' was not a number'); this.enemies.splice(i, 1); }
    }
    var b = this.boss;
    if (b && (f = bad(b))) {
      Forge.err('boss.' + f + ' was not a number');
      if (b.lastGood) for (var k2 in b.lastGood) b[k2] = b.lastGood[k2];
      else { b.x = this.level.bossSpawn.x - b.w / 2; b.y = this.level.floorY - b.h; b.vx = 0; b.hp = b.maxHp; }
    } else if (b) b.lastGood = { x: b.x, y: b.y, vx: b.vx, hp: b.hp };
    var lists = [this.bolts, this.waves, this.pillars, this.debris];
    for (j = 0; j < lists.length; j++) {
      for (i = lists[j].length - 1; i >= 0; i--) {
        if (!isFinite(lists[j][i].x) || !isFinite(lists[j][i].y)) { Forge.err('projectile position was not a number'); lists[j].splice(i, 1); }
      }
    }
  },

  updatePickups: function (dt) {
    var L = this.level, p = this.player, C = this.C;
    if (!p || p.dead) return;
    var i, pcx = p.x + p.w / 2, pcy = p.y + p.h / 2, st = Forge.Game.stats;
    for (i = 0; i < L.pickups.length; i++) {
      var g = L.pickups[i];
      if (g.taken) continue;
      if (dist2(g.x, g.y, pcx, pcy) < 34 * 34) {
        if (g.kind === 'heal') {
          g.taken = true;
          if (p.hp < p.maxHp) { p.hp++; Forge.Audio.sfx('heal'); Forge.FX.text(g.x, g.y - 14, '+1 ' + (Forge.cfg('text', {}).healWord || 'HEAL'), Forge.pal('heal'), 15); }
          else { st.coins += 5; Forge.Audio.sfx('pick'); Forge.FX.text(g.x, g.y - 14, '+5', C.accent, 15); }
          Forge.FX.burst(g.x, g.y, 18, { cols: [Forge.pal('heal'), '#ffffff'], spMax: 190, g: 60, kind: 'glow' });
          Forge.FX.ring(g.x, g.y, 6, 60, 0.5, Forge.pal('heal'), 3);
        } else {
          g.taken = true; st.coins++;
          st.score += num(Forge.cfg('coinScore', 0));
          Forge.Audio.sfx('pick');
          Forge.FX.burst(g.x, g.y, 10, { cols: [C.accent, '#ffffff'], spMax: 150, g: 100, kind: 'glow', lifeMax: 0.5 });
          Forge.FX.text(g.x, g.y - 10, '+1', C.accent, 14);
        }
      }
    }
    for (i = 0; i < L.checkpoints.length; i++) {
      var c = L.checkpoints[i];
      if (c.active) continue;
      if (Math.abs(c.x - pcx) < 40 && Math.abs(c.y - (p.y + p.h)) < 90) {
        c.active = true;
        p.spawnX = c.x - p.w / 2; p.spawnY = c.y - p.h - 4;
        Forge.Audio.sfx('checkpoint');
        Forge.FX.ring(c.x, c.y - 46, 8, 90, 0.7, C.glow, 3);
        Forge.FX.burst(c.x, c.y - 46, 22, { cols: [C.glow2, '#ffffff'], spMax: 200, g: -30, kind: 'glow' });
        Forge.FX.text(c.x, c.y - 80, Forge.cfg('text', {}).checkpointWord || 'CHECKPOINT', C.glow2, 16);
        st.checkpoints++;
      }
    }
  },

  // ---------------------------------------------------------------- player
  updatePlayer: function (dt) {
    var p = this.player;
    if (!p) return;
    var L = this.level, F = Forge.FEEL, In = Forge.Input, FX = Forge.FX, Cam = Forge.Cam, Audio = Forge.Audio, C = this.C;
    var abil = Forge.cfg('abilities', {});
    var dashOn = abil.dash !== false;
    p.animT += dt; p.blinkT -= dt;
    if (p.blinkT <= 0) { p.blink = !p.blink; p.blinkT = p.blink ? 0.11 : rnd(1.6, 4.5); }

    if (p.dead) {
      p.deadT += dt;
      p.vy = Math.min(p.vy + F.gravity * dt, F.maxFall);
      p.x += p.vx * dt; p.y += p.vy * dt; p.vx *= 0.96;
      return;
    }

    if (p.invuln > 0) p.invuln -= dt;
    if (p.hurtT > 0) p.hurtT -= dt;
    if (p.dashCd > 0) p.dashCd -= dt;
    if (p.attackCd > 0) p.attackCd -= dt;
    if (p.landT > 0) p.landT -= dt;

    var ax = 0;
    if (In.isDown('left')) ax -= 1;
    if (In.isDown('right')) ax += 1;
    if (ax !== 0 && p.dashT <= 0) p.face = ax;

    var dashing = p.dashT > 0;
    if (dashing) {
      p.dashT -= dt;
      p.vx = p.dashDir * F.dashSpeed; p.vy = 0;
      if (Math.random() < 0.7) {
        FX.add({ x: p.x + p.w / 2 + rnd(-6, 6), y: p.y + rnd(4, p.h - 4), vx: -p.dashDir * rnd(20, 90), vy: rnd(-20, 20),
          life: 0.3, size: rnd(2, 5), col: Forge.pal('accent2'), g: 0, drag: 0.9, kind: 'glow' });
      }
      if (p.trail.length === 0 || p.animT - (p._lastTrail || 0) > 0.022) {
        p._lastTrail = p.animT;
        p.trail.push({ x: p.x, y: p.y, w: p.w, h: p.h, face: p.face, a: 1 });
        if (p.trail.length > 6) p.trail.shift();
      }
      if (p.dashT <= 0) p.vx = p.dashDir * F.runSpeed * 0.85;
    } else {
      if (p.trail.length) p.trail.shift();
      var acc = p.onGround ? F.accel : F.accel * F.airControl;
      if (ax !== 0) p.vx = approach(p.vx, ax * F.runSpeed, acc * dt);
      else p.vx = approach(p.vx, 0, (p.onGround ? F.decel : F.decel * 0.17) * dt);
      var g = F.gravity;
      if (p.vy < 0 && !In.isDown('jump')) g *= Math.max(1, F.jumpCut);
      if (p.vy > 0) g *= 1.12;
      p.vy = Math.min(p.vy + g * dt, F.maxFall);
    }

    // ---- jump: buffer + coyote time
    if (In.justPressed('jump')) p.buf = F.bufferMs / 1000;
    if (p.buf > 0) p.buf -= dt;
    if (p.onGround) { p.coyote = F.coyoteMs / 1000; p.canDash = true; }
    else if (p.coyote > 0) p.coyote -= dt;
    var wantDrop = In.isDown('down') && In.justPressed('jump') && p.onGround && p.ride && p.ride.oneWay;
    if (p.buf > 0 && p.coyote > 0 && !dashing && !wantDrop) {
      p.vy = -F.jumpVel; p.buf = 0; p.coyote = 0; p.sy = 1.28; p.sx = 0.78;
      Audio.sfx('jump');
      FX.dust(p.x + p.w / 2, p.y + p.h, 6, Forge.pal('groundLight'));
      FX.ring(p.x + p.w / 2, p.y + p.h, 4, 26, 0.25, rgba(C.glow, 0.6), 2);
    }
    if (F.jumpCut > 1 && !In.isDown('jump') && p.vy < -180) p.vy *= 0.86;

    // ---- dash
    if (dashOn && In.justPressed('dash') && p.dashCd <= 0 && p.canDash && !dashing) {
      p.dashT = F.dashMs / 1000; p.dashCd = F.dashCdMs / 1000;
      p.dashDir = ax !== 0 ? ax : p.face; p.face = p.dashDir; p.canDash = false;
      p.invuln = Math.max(p.invuln, p.dashT + 0.06);
      p.sy = 0.8; p.sx = 1.25;
      Audio.sfx('dash'); Cam.shake(3);
      FX.burst(p.x + p.w / 2, p.y + p.h / 2, 14, { ang: p.dashDir > 0 ? Math.PI : 0, spread: 0.7,
        cols: [Forge.pal('accent2'), '#ffffff', C.glow], spMin: 80, spMax: 300, g: 0, kind: 'spark', lifeMax: 0.4 });
      FX.ring(p.x + p.w / 2, p.y + p.h / 2, 6, 44, 0.3, rgba(Forge.pal('accent2'), 0.8), 3);
    }

    // ---- attack. Each swing owns a fresh hit set, so one swing hits each target once and the next swing hits again (rule 2).
    if (In.justPressed('attack') && p.attackCd <= 0 && p.attackT <= 0) {
      var atkS = Math.max(0.05, F.attackMs / 1000);
      p.ATK_TIME = atkS; p.attackT = atkS; p.attackCd = atkS + F.attackCdMs / 1000;
      p.attack = { hit: new Set() };
      Audio.sfx('slash');
      if (!p.onGround) p.vy *= 0.7;
      p.vx += p.face * 90;
      FX.burst(p.x + p.w / 2 + p.face * 26, p.y + 16, 6, { ang: p.face > 0 ? 0 : Math.PI, spread: 0.9,
        cols: ['#ffffff', C.glow], spMax: 180, g: 0, kind: 'spark', lifeMax: 0.3 });
    }
    if (p.attackT > 0) {
      p.attackT -= dt;
      var ap = 1 - p.attackT / p.ATK_TIME;
      if (ap > 0.12 && ap < 0.62 && p.attack) this.playerAttackHit(p);
    }

    // ---- move & collide
    var wasGround = p.onGround, prevVy = p.vy;
    var drop = In.isDown('down') && In.justPressed('jump');
    var r = Forge.World.moveBody(p, L.solids, dt, drop);
    p.onGround = r.ground; p.ride = r.ride;
    if (r.ground && !wasGround) {
      var hard = prevVy > 520;
      p.sy = hard ? 0.68 : 0.82; p.sx = hard ? 1.3 : 1.16; p.landT = 0.14;
      Audio.sfx('land');
      FX.dust(p.x + p.w / 2, p.y + p.h, hard ? 12 : 6, Forge.pal('groundLight'));
      if (hard) { Cam.shake(3.5); FX.ring(p.x + p.w / 2, p.y + p.h, 6, 40, 0.3, rgba(C.glow, 0.5), 2); }
    }
    p.sx = lerp(p.sx, 1, dt * 12); p.sy = lerp(p.sy, 1, dt * 12);
    if (p.onGround && Math.abs(p.vx) > 20) p.runPhase += dt * Math.abs(p.vx) * 0.055;
    p.groundY = Forge.World.probeGround(p.x + p.w / 2, p.y + p.h, L.solids);

    // scarf points (cosmetic trail; art may draw it)
    var nx = p.x + p.w / 2 - p.face * 6, ny = p.y + 16;
    p.scarf.unshift({ x: nx, y: ny });
    if (p.scarf.length > 9) p.scarf.pop();
    for (var s = 1; s < p.scarf.length; s++) {
      p.scarf[s].x = lerp(p.scarf[s].x, p.scarf[s - 1].x - p.face * 2, 0.45);
      p.scarf[s].y = lerp(p.scarf[s].y, p.scarf[s - 1].y + 1.4 - p.vy * 0.004, 0.4);
    }

    // ---- things that hurt
    var pr = { x: p.x + 4, y: p.y + 4, w: p.w - 8, h: p.h - 6 }, i;
    for (i = 0; i < L.hazards.length; i++) {
      if (aabb(pr, L.hazards[i])) { this.hurtPlayer(1, L.hazards[i].x + L.hazards[i].w / 2); break; }
    }
    for (i = 0; i < this.enemies.length; i++) {
      var e = this.enemies[i];
      if (e.dead || e.spawnT > 0 || !aabb(pr, e)) continue;
      if (e.def.explode) { if (e.fuse <= 0) this.explode(e); }
      else if (e.def.dmg > 0) this.hurtPlayer(e.def.dmg, e.x + e.w / 2);
    }
    var b = this.boss;
    if (b && !b.dead && b.contact && b.state !== 'sleep' && b.state !== 'intro') {
      if (aabb(pr, b.contact)) this.hurtPlayer(1, b.x + b.w / 2);
    }
    for (i = 0; i < this.bolts.length; i++) {
      var bo = this.bolts[i];
      if (bo.dead || bo.friendly) continue;
      var hs = num(bo.hit, 6);
      if (aabb(pr, { x: bo.x - hs, y: bo.y - hs, w: hs * 2, h: hs * 2 })) {
        bo.dead = true;
        this.hurtPlayer(num(bo.dmg, 1), bo.x);
        FX.burst(bo.x, bo.y, 12, { cols: [C.glow2, '#ffffff'], spMax: 200, g: 200, kind: 'spark' });
      }
    }
    for (i = 0; i < this.pillars.length; i++) {
      var td = this.pillars[i];
      if (td.risen > 0.3 && !td.hit && aabb(pr, { x: td.x - 12, y: td.y - 70 * Math.min(1, td.risen), w: 24, h: 70 })) {
        td.hit = true; this.hurtPlayer(1, td.x);
      }
    }
    for (i = 0; i < this.waves.length; i++) {
      var w = this.waves[i];
      if (!w.dead && aabb(pr, { x: w.x - 16, y: w.y - 40, w: 32, h: 42 })) this.hurtPlayer(1, w.x);
    }
    // ---- pit
    if (p.y > L.h + 120) {
      this.hurtPlayer(1, p.x, true);
      if (!p.dead) this.respawn();
    }
  },

  // ---------------------------------------------------------------- player combat
  playerAttackHit: function (p) {
    var F = Forge.FEEL, reach = F.attackReach, hh = 36;
    var box = { x: p.face > 0 ? p.x + p.w - 6 : p.x - reach + 6, y: p.y + 1, w: reach, h: hh };
    var set = p.attack.hit, i, dmg = num(Forge.cfg('player', {}).damage, 1);
    for (i = 0; i < this.enemies.length; i++) {
      var e = this.enemies[i];
      if (e.dead || e.spawnT > 0 || set.has(e) || !aabb(box, e)) continue;
      set.add(e);
      this.hitEnemy(e, dmg, p.x + p.w / 2, p.face);
    }
    var b = this.boss;
    if (b && !b.dead && !set.has(b) && b.hittable && Forge.Boss.hurtBest(b, box)) {
      set.add(b);
      Forge.Boss.hit(b, dmg, p.x + p.w / 2, p.face, box);
    }
  },

  hitEnemy: function (e, dmg, fromX, dir) {
    if (e.dead) return;
    var FX = Forge.FX, C = this.C, F = Forge.FEEL;
    var mult = (e.stunT > 0) ? 2 : 1;
    e.hp -= dmg * mult; e.hurtT = 0.13; e.kbT = 0.16;
    var kb = (e.def.kb || 150) * mult * F.knockback;
    if (e.behavior !== 'shooter' && !e.def.noKnockback) { e.vx = dir * kb * (e.def.kbMul === undefined ? 1 : e.def.kbMul); }
    if (e.def.fly) e.vy = -120 * F.knockback;
    FX.stop(0.055); Forge.Cam.shake(mult > 1 ? 6 : 4);
    Forge.Audio.sfx('hit');
    var hx = e.x + e.w / 2, hy = e.y + e.h / 2;
    FX.burst(hx, hy, mult > 1 ? 18 : 11, { ang: dir > 0 ? 0 : Math.PI, spread: 1.1,
      cols: ['#ffffff', C.glow2, C.crust], spMin: 60, spMax: 320, g: 420, kind: 'spark', lifeMax: 0.45 });
    FX.ring(hx, hy, 4, mult > 1 ? 46 : 30, 0.24, 'rgba(255,255,255,0.85)', 2);
    if (mult > 1) FX.text(hx, hy - 26, 'CRIT', Forge.pal('coin'), 17);
    if (e.hp <= 0) this.killEnemy(e, dir);
  },

  killEnemy: function (e, dir) {
    if (e.dead) return;
    e.dead = true; e.deadT = 0; e.hp = Math.max(0, e.hp);
    var FX = Forge.FX, C = this.C, st = Forge.Game.stats;
    var hx = e.x + e.w / 2, hy = e.y + e.h / 2;
    Forge.Audio.sfx('kill'); FX.stop(0.07); Forge.Cam.shake(6);
    FX.burst(hx, hy, 26, { cols: [C.crust, C.glow2, '#ffffff', C.glow], spMin: 60, spMax: 380, g: 620, kind: 'spark', lifeMax: 0.7 });
    FX.burst(hx, hy, 10, { cols: [C.rockLit, C.rock], spMax: 220, g: 900, kind: 'shard', lifeMax: 0.8, sizeMax: 5 });
    FX.ring(hx, hy, 6, 62, 0.4, rgba(C.glow, 0.8), 3);
    var sc = num(e.def.score, 10);
    st.score += sc; st.kills++;
    if (this.player) this.player.kills++;
    FX.text(hx, hy - 20, '+' + sc, C.accent, 15);
    if (Math.random() < num(Forge.cfg('coinDropChance', 0.25), 0.25)) {
      this.level.pickups.push({ x: hx, y: hy, kind: 'coin', taken: false, seed: rnd(0, 6), drop: true });
    }
    if (e.def.explode && !e.boomed) this.explode(e, true);
  },

  explode: function (e, byHit) {
    if (e.boomed) return;
    e.boomed = true;
    var ex = e.def.explode || {}, FX = Forge.FX, C = this.C;
    var hx = e.x + e.w / 2, hy = e.y + e.h / 2;
    e.dead = true;
    Forge.Audio.sfx('kill'); Forge.Cam.shake(7); FX.stop(0.05);
    FX.ring(hx, hy, 8, 90, 0.4, 'rgba(255,140,140,0.9)', 4);
    FX.burst(hx, hy, 30, { cols: ['#ff8a5c', '#ffd166', '#ffffff', C.glow2], spMin: 80, spMax: 420, g: 300, kind: 'glow', lifeMax: 0.6 });
    var blast = num(ex.blast, 80);
    for (var i = 0; i < this.enemies.length; i++) {          // chain reactions are fun
      var o = this.enemies[i];
      if (o === e || o.dead) continue;
      if (dist2(o.x + o.w / 2, o.y + o.h / 2, hx, hy) < blast * blast) this.hitEnemy(o, num(ex.dmg, 2), hx, sign(o.x - hx) || 1);
    }
    var p = this.player;
    if (!byHit && p && !p.dead && dist2(p.x + p.w / 2, p.y + p.h / 2, hx, hy) < num(ex.hurt, 62) * num(ex.hurt, 62)) this.hurtPlayer(1, hx);
  },

  hurtPlayer: function (dmg, fromX, isPit) {
    var p = this.player, Game = Forge.Game, F = Forge.FEEL, FX = Forge.FX;
    if (!p || p.dead || p.invuln > 0 || Game.god) return;
    p.hp -= dmg; p.invuln = F.invulnMs / 1000; p.hurtT = 0.3;
    var dir = sign((p.x + p.w / 2) - fromX) || 1;
    if (isPit) p.vx = 0;
    else { p.vx = dir * 280 * F.knockback; p.vy = -280 * F.knockback; p.dashT = 0; }
    Forge.Audio.sfx('hurt'); FX.stop(0.1); Forge.Cam.shake(11);
    FX.flash(0.34, '#ff2b4e');
    FX.burst(p.x + p.w / 2, p.y + p.h / 2, 22, { cols: ['#ff6b6b', '#ffd166', '#ffffff'], spMin: 60, spMax: 340, g: 500, kind: 'spark', lifeMax: 0.6 });
    FX.ring(p.x + p.w / 2, p.y + p.h / 2, 8, 70, 0.35, 'rgba(255,80,110,0.9)', 3);
    FX.text(p.x + p.w / 2, p.y - 6, '-' + dmg, Forge.pal('danger'), 18);
    Game.stats.hits = (Game.stats.hits || 0) + 1;
    if (p.hp <= 0) { p.hp = 0; this.killPlayer(); }
  },

  killPlayer: function () {
    var p = this.player, FX = Forge.FX;
    if (p.dead) return;
    p.dead = true; p.deadT = 0; p.vy = -340; p.vx = -p.face * 90;
    Forge.Audio.sfx('death'); Forge.Audio.stopMusic();
    FX.slow(0.9, 0.35); Forge.Cam.shake(14); FX.flash(0.5, '#ff2b4e');
    FX.burst(p.x + p.w / 2, p.y + p.h / 2, 46, { cols: [Forge.pal('accent2'), '#ff8a5c', '#ffffff'], spMin: 60, spMax: 460, g: 380, kind: 'glow', lifeMax: 1.1 });
    Forge.Game.onPlayerDeath();
  },

  respawn: function () {
    var p = this.player, FX = Forge.FX;
    p.x = p.spawnX; p.y = p.spawnY; p.vx = 0; p.vy = 0; p.invuln = 1.2; p.dashT = 0; p.attackT = 0;
    p.scarf.length = 0; p.trail.length = 0;
    Forge.Cam.snapTo(p.x - VW / 2, p.y - VH / 2);
    FX.flash(0.3, this.C.glow);
    FX.burst(p.x + p.w / 2, p.y + p.h / 2, 20, { cols: [this.C.glow, '#ffffff'], spMax: 240, g: 0, kind: 'glow' });
  },

  // ---------------------------------------------------------------- enemies
  updateEnemy: function (e, dt) {
    if (e.dead) return;
    var L = this.level, p = this.player;
    e.anim += dt;
    if (e.hurtT > 0) e.hurtT -= dt;
    if (e.spawnT > 0) { e.spawnT -= dt; return; }
    var c = {
      p: p, L: L, F: Forge.FEEL, FX: Forge.FX, C: this.C, dt: dt,
      pcx: p.x + p.w / 2, pcy: p.y + p.h / 2, ecx: e.x + e.w / 2, ecy: e.y + e.h / 2
    };
    c.dx = c.pcx - c.ecx; c.dy = c.pcy - c.ecy; c.adist = Math.abs(c.dx);
    c.sp = num(e.def.speed, 0) * num(c.F.enemySpeedMul, 1);
    var fn = this['_b_' + e.behavior] || this._b_walker;
    fn.call(this, e, c);
    e.x = clamp(e.x, 4, L.w - e.w - 4);
    if (e.def.fly) e.y = clamp(e.y, 20, L.h - e.h - 20);
  },

  // walker: patrols, turns at ledges and walls; optional `chase: true` follows the player when close
  _b_walker: function (e, c) {
    var L = c.L, d = e.def;
    if (e.kbT > 0) { e.kbT -= c.dt; e.vx = approach(e.vx, 0, 700 * c.dt); }
    else {
      var sp = c.sp;
      if (d.chase && c.adist < num(d.sight, 260) && Math.abs(c.dy) < num(d.sightY, 80) && !c.p.dead) { e.dir = sign(c.dx) || e.dir; sp *= num(d.chaseMul, 1.6); }
      e.vx = e.dir * sp;
      if (d.ledge !== false && !Forge.World.solidAhead(c.ecx, e.y + e.h, L.solids, e.dir)) e.dir *= -1;
      if (Forge.World.overlapsSolid(c.ecx + e.dir * (e.w / 2 + 4), e.y + e.h - 10, 8, 8, L.solids)) e.dir *= -1;
    }
    e.vy = Math.min(e.vy + c.F.gravity * c.dt, c.F.maxFall);
    var r = Forge.World.moveBody(e, L.solids, c.dt, false);
    e.onGround = r.ground;
    if (r.hitWall) e.dir *= -1;
  },

  // charger: patrols, winds up when the player is level and close, charges, then recovers (or is stunned and takes double damage)
  _b_charger: function (e, c) {
    var L = c.L, d = e.def, FX = c.FX, F = c.F, st = e.state;
    if (e.kbT > 0) { e.kbT -= c.dt; if (d.stunS) e.vx = approach(e.vx, 0, 600 * c.dt); }
    else if (st === 'patrol' || st === 'idle') {
      e.vx = e.dir * c.sp;
      if (!Forge.World.solidAhead(c.ecx, e.y + e.h, L.solids, e.dir)) e.dir *= -1;
      if (Forge.World.overlapsSolid(c.ecx + e.dir * (e.w / 2 + 4), e.y + e.h - 10, 8, 8, L.solids)) e.dir *= -1;
      if (c.adist < num(d.sight, 300) && Math.abs(c.dy) < num(d.sightY, 70) && !c.p.dead) {
        e.state = 'wind'; e.t = num(d.windS, 0.42); e.dir = sign(c.dx) || e.dir;
        if (d.windSfx) Forge.Audio.sfx(d.windSfx); else FX.text(c.ecx, e.y - 12, '!', Forge.pal('danger'), 18);
      }
    } else if (st === 'wind') {
      e.vx = 0; e.t -= c.dt;
      if (d.stunS) Forge.Cam.shake(1.2);
      if (Math.random() < 0.4) FX.add({ x: c.ecx + rnd(-12, 12), y: e.y + e.h - 4, vx: rnd(-20, 20), vy: rnd(-60, -20), life: 0.3, size: 2, col: Forge.pal('danger'), g: 0, kind: 'glow' });
      if (e.t <= 0) {
        e.state = 'attack'; e.t = num(d.chargeS, 0.6); e.vx = e.dir * num(d.chargeSpeed, 250) * num(F.enemySpeedMul, 1);
        Forge.Audio.sfx(d.stunS ? 'thud' : 'shoot'); if (d.stunS) Forge.Cam.shake(5);
      }
    } else if (st === 'attack') {
      e.t -= c.dt;
      if (Math.random() < 0.5) FX.dust(c.ecx - e.dir * 10, e.y + e.h, 1, Forge.pal('groundLight'));
      var wall = d.stunS ? Forge.World.overlapsSolid(c.ecx + e.dir * (e.w / 2 + 6), e.y + 8, 12, e.h - 12, L.solids) : null;
      if (e.t <= 0 || wall) {
        if (d.stunS) {
          e.state = 'stun'; e.t = d.stunS; e.vx = 0; e.stunT = d.stunS;
          Forge.Cam.shake(9); Forge.Audio.sfx('thud');
          FX.dust(c.ecx + e.dir * 24, e.y + e.h, 16, Forge.pal('groundLight'));
          FX.burst(c.ecx + e.dir * 24, e.y + 30, 14, { cols: [c.C.crust, '#ffffff'], spMax: 260, g: 500, kind: 'shard' });
        } else { e.state = 'recover'; e.t = num(d.recoverS, 0.45); }
      }
    } else if (st === 'stun') {
      e.stunT -= c.dt; e.t -= c.dt; e.vx = approach(e.vx, 0, 800 * c.dt);
      if (Math.random() < 0.25) FX.add({ x: c.ecx + rnd(-16, 16), y: e.y + 6, vx: rnd(-20, 20), vy: rnd(-40, -10), life: 0.5, size: 2, col: Forge.pal('coin'), g: 60, kind: 'glow' });
      if (e.t <= 0) { e.state = 'patrol'; e.stunT = 0; }
    } else {   // recover
      e.vx = approach(e.vx, 0, 900 * c.dt); e.t -= c.dt;
      if (e.t <= 0) e.state = 'patrol';
    }
    e.vy = Math.min(e.vy + F.gravity * c.dt, F.maxFall);
    var r = Forge.World.moveBody(e, L.solids, c.dt, false);
    e.onGround = r.ground;
    if (r.hitWall && (e.state === 'attack' || e.state === 'patrol')) {
      e.dir *= -1;
      if (e.state === 'attack' && !d.stunS) { e.state = 'recover'; e.t = 0.4; Forge.Cam.shake(2); FX.dust(c.ecx + e.dir * 14, e.y + e.h, 5, Forge.pal('groundLight')); }
    }
  },

  // flyer: drifts toward the player with a wobble
  _b_flyer: function (e, c) {
    var d = e.def;
    e.ph += c.dt;
    var sp = c.sp * (Math.abs(c.dy) < num(d.sense, 240) ? 1 : 0.4);
    var tvx = clamp(c.dx, -1, 1) * sp * 0.9;
    var tvy = clamp(c.dy - 26, -120, 120) * 0.8;
    if (c.p.dead || c.adist > num(d.sight, 900)) { tvx = 0; tvy = 0; }
    e.vx = lerp(e.vx, tvx + Math.sin(e.ph * 1.7) * 26, c.dt * 2.2);
    e.vy = lerp(e.vy, tvy + Math.cos(e.ph * 2.3) * 20, c.dt * 2.2);
    e.x += e.vx * c.dt; e.y += e.vy * c.dt;
    e.dir = sign(e.vx) || e.dir;
    if (Math.random() < 0.12) c.FX.add({ x: c.ecx + rnd(-8, 8), y: e.y + e.h, vx: rnd(-10, 10), vy: rnd(10, 40), life: 0.5, size: 2, col: c.C.glow2, g: -20, kind: 'glow' });
  },

  // shooter: stands still, turns toward the player, charges, fires a projectile
  _b_shooter: function (e, c) {
    var d = e.def;
    e.dir = (c.adist < num(d.range, 440) + 80) ? (sign(c.dx) || e.dir) : e.dir;
    var inRange = c.adist < num(d.range, 440) && Math.abs(c.dy) < num(d.rangeY, 240) && !c.p.dead;
    if (inRange) {
      e.chargeT += c.dt;
      if (e.chargeT >= e.CHARGE_TIME) {
        e.chargeT = 0;
        var sh = d.shot || {}, mz = d.muzzle || { x: 10, y: 12 };
        var mx = c.ecx + e.dir * mz.x, my = e.y + mz.y;
        var ang = Math.atan2(c.pcy - 10 - my, c.pcx - mx), spd = num(sh.speed, 285) * num(c.F.enemySpeedMul, 1);
        var n = Math.max(1, num(sh.count, 1)), spread = num(sh.spread, 0.2);
        for (var i = 0; i < n; i++) {
          var a = ang + (i - (n - 1) / 2) * spread;
          this.shoot({ x: mx, y: my, vx: Math.cos(a) * spd, vy: Math.sin(a) * spd, g: num(sh.g, 120), life: num(sh.life, 3.2), dmg: num(sh.dmg, 1), size: num(sh.size, 6) });
        }
        Forge.Audio.sfx('shoot');
        c.FX.burst(mx, my, 8, { ang: ang, spread: 0.5, cols: [c.C.glow2, '#ffffff'], spMax: 200, g: 0, kind: 'spark', lifeMax: 0.3 });
        Forge.Cam.shake(1.5);
      }
    } else e.chargeT = Math.max(0, e.chargeT - c.dt * 1.5);
    if (c.sp > 0) {   // optional slow patrol
      e.vx = e.dir * c.sp * 0;
    }
    e.vy = Math.min(e.vy + c.F.gravity * c.dt, c.F.maxFall);
    var r = Forge.World.moveBody(e, c.L.solids, c.dt, false);
    e.onGround = r.ground;
  },

  // hopper: hops toward the player; with `explode` it blows up when close (or when killed)
  _b_hopper: function (e, c) {
    var d = e.def, ex = d.explode;
    e.vy = Math.min(e.vy + c.F.gravity * c.dt, c.F.maxFall);
    var hs = d.hopS || [0.7, 1.2];
    e.hopT = (e.hopT === undefined) ? rnd(0.2, 0.9) : e.hopT - c.dt;
    if (e.onGround && e.hopT <= 0 && !c.p.dead && c.adist < num(d.sight, 700)) {
      e.hopT = rnd(hs[0], hs[1]);
      e.vy = -num(d.hopVy, 400);
      e.vx = clamp(c.dx, -1, 1) * num(d.hopVx, 130) * num(c.F.enemySpeedMul, 1);
      e.dir = sign(e.vx) || e.dir;
      c.FX.dust(c.ecx, e.y + e.h, 4, Forge.pal('groundLight'));
    }
    if (e.onGround) e.vx = approach(e.vx, 0, 500 * c.dt);
    if (ex) {
      if (c.adist < num(ex.trigger, 70) && Math.abs(c.dy) < 60 && !c.p.dead) {
        e.fuse = (e.fuse || 0) + c.dt;
        if (e.fuse > num(ex.fuse, 0.3)) { this.explode(e); return; }
      } else e.fuse = 0;
    }
    var r = Forge.World.moveBody(e, c.L.solids, c.dt, false);
    e.onGround = r.ground;
  },

  // ---------------------------------------------------------------- projectiles
  shoot: function (o) {
    var b = { x: num(o.x), y: num(o.y), vx: num(o.vx), vy: num(o.vy), g: num(o.g), life: num(o.life, 3), t: 0, dead: false,
      dmg: num(o.dmg, 1), size: num(o.size, 6), hit: num(o.hit, num(o.size, 6)), friendly: !!o.friendly };
    this.bolts.push(b);
    return b;
  },
  updateBolts: function (dt) {
    var L = this.level;
    for (var i = this.bolts.length - 1; i >= 0; i--) {
      var b = this.bolts[i];
      b.t += dt; b.vy += b.g * dt; b.x += b.vx * dt; b.y += b.vy * dt;
      if (b.t > b.life || b.x < -60 || b.x > L.w + 60 || b.y > L.h + 60 || b.y < -200) b.dead = true;
      else if (Forge.World.overlapsSolid(b.x - 4, b.y - 4, 8, 8, L.solids)) {
        b.dead = true;
        Forge.FX.burst(b.x, b.y, 8, { cols: [this.C.glow2, '#ffffff'], spMax: 160, g: 300, kind: 'spark', lifeMax: 0.3 });
      }
      if (b.dead) this.bolts.splice(i, 1);
    }
  },
  updateWaves: function (dt) {
    for (var i = this.waves.length - 1; i >= 0; i--) {
      var w = this.waves[i];
      w.x += w.dir * w.speed * dt; w.life -= dt;
      if (Math.random() < 0.6) {
        Forge.FX.add({ x: w.x + rnd(-10, 10), y: w.y - rnd(0, 20), vx: -w.dir * rnd(20, 90), vy: rnd(-120, -20),
          life: 0.4, size: rnd(2, 4), col: this.C.glow, g: 400, kind: 'spark' });
      }
      if (w.life <= 0 || w.x < -40 || w.x > this.level.w + 40) this.waves.splice(i, 1);
    }
  },
  updatePillars: function (dt) {
    for (var i = this.pillars.length - 1; i >= 0; i--) {
      var td = this.pillars[i];
      td.t += dt;
      if (td.phase === 'tele' && td.t > td.teleT) { td.phase = 'rise'; td.t = 0; Forge.Audio.sfx('thud'); Forge.Cam.shake(3); }
      else if (td.phase === 'rise') {
        td.risen = Math.min(1, td.risen + dt * 5);
        if (td.t > 0.9) { td.phase = 'fall'; td.t = 0; }
      } else if (td.phase === 'fall') {
        td.risen = Math.max(0, td.risen - dt * 3);
        if (td.t > 0.5) this.pillars.splice(i, 1);
      }
    }
  },
  updateDebris: function (dt) {
    for (var i = this.debris.length - 1; i >= 0; i--) {
      var d = this.debris[i];
      d.vy += Forge.FEEL.gravity * 0.8 * dt;
      d.x += d.vx * dt; d.y += d.vy * dt; d.rot += d.spin * dt;
      if (d.y > d.gy) {
        this.debris.splice(i, 1);
        Forge.FX.dust(d.x, d.gy, 5, Forge.pal('groundLight'));
        Forge.FX.burst(d.x, d.gy, 5, { cols: [this.C.rockLit], spMax: 120, g: 600, kind: 'shard' });
      }
    }
  },
  spawnWave: function (x, dir, speed) {
    this.waves.push({ x: num(x), y: this.level.floorY, dir: dir, speed: num(speed, 330), life: 3.0, maxLife: 3.0, dead: false });
  },
  spawnPillar: function (x, delay) {
    this.pillars.push({ x: num(x), y: this.level.floorY, t: -num(delay), phase: 'tele', teleT: 0.72, risen: 0, hit: false });
  },
  spawnDebris: function (x, n) {
    for (var i = 0; i < n; i++) {
      this.debris.push({ x: num(x) + rnd(-160, 160), y: -40 - rnd(0, 120), vx: rnd(-40, 40), vy: rnd(40, 160),
        rot: rnd(0, 6.28), spin: rnd(-6, 6), size: rnd(5, 13), gy: this.level.floorY, dead: false });
    }
  },

  // ---------------------------------------------------------------- draw
  draw: function (ctx, env) {
    var L = this.level, art = Forge.art, i;
    for (i = 0; i < this.pillars.length; i++) art.pillar(ctx, this.pillars[i], env);
    for (i = 0; i < this.waves.length; i++) art.wave(ctx, this.waves[i], env);
    for (i = 0; i < L.pickups.length; i++) if (!L.pickups[i].taken) art.pickup(ctx, L.pickups[i], env);
    for (i = 0; i < L.checkpoints.length; i++) art.checkpoint(ctx, L.checkpoints[i], env);
    if (L.exit) art.exit(ctx, L.exit, env);
    for (i = 0; i < this.enemies.length; i++) {
      var e = this.enemies[i];
      if (e.dead) continue;
      ctx.save();
      if (e.spawnT > 0) ctx.globalAlpha = clamp(1 - e.spawnT / 0.6, 0, 1);
      art.enemyDraw(ctx, e, env);
      ctx.restore();
    }
    var b = this.boss;
    if (b) {
      ctx.save();
      if (b.state === 'intro' || b.state === 'sleep') ctx.globalAlpha = clamp(b.state === 'sleep' ? 0.35 : 0.35 + b.t / 1.2, 0.15, 1);
      art.boss(ctx, b, env);
      ctx.restore();
    }
    for (i = 0; i < this.debris.length; i++) art.debris(ctx, this.debris[i], env);
    for (i = 0; i < this.bolts.length; i++) art.projectile(ctx, this.bolts[i], env);
    var p = this.player;
    if (p) {
      // Rule 6: a rim light keeps the player readable against any background.
      var rim = Forge.cfg('rim', {});
      ctx.save();
      if (rim.on !== false) { ctx.shadowColor = rim.color || Forge.pal('rim'); ctx.shadowBlur = num(rim.blur, 7); }
      art.player(ctx, p, env);
      ctx.restore();
    }
  }
};
