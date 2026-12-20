/* ============================================================
   FORGE side kit - boss.js
   Boss framework: phases, attack patterns as data, hittable windows.
   The boss data format is documented in README.md. Attack events:
   shoot, wave, debris, pillar, summon, fx. Rule 5: every hittable
   window lasts at least 1.5 s and the boss is always reachable.
   ============================================================ */
"use strict";

Forge.Boss = {
  MIN_WINDOW: 1.5,          // seconds the boss is hittable between two unhittable stretches (rule 5)

  make: function (level, data) {
    var F = Forge.FEEL, sp = level.bossSpawn;
    var hp = Math.max(1, Math.round(num(data.hp, 40) * num(F.bossHpMul, 1)));
    var w = num(data.w, 120), h = num(data.h, 120);
    var b = {
      data: data, name: data.name || 'BOSS', w: w, h: h,
      x: sp.x - w / 2, y: level.floorY - h, hp: hp, maxHp: hp, phase: 1, face: -1,
      state: data.startAwake ? 'intro' : 'sleep', t: 0, anim: 0, cool: 1, hurtT: 0, exposed: false, hittable: true,
      dead: false, deadT: 0, vx: 0, vulnT: 99, bob: 0, contact: null, atk: null, fired: {}, lastAtk: null, atkCount: 0,
      lastGood: null, _done: false
    };
    if (data.init) { try { data.init(b); } catch (e) { Forge.err('boss.init: ' + e); } }
    return b;
  },

  phaseData: function (b) {
    var ph = b.data.phases || [{ below: 1, cool: [1.2, 1.8], attacks: Object.keys(b.data.attacks || {}) }];
    return ph[Math.min(ph.length, b.phase) - 1];
  },
  // number that may scale with the phase:  { n: 2, nPerPhase: 1, nByPhase: [2,3,4] }
  pv: function (o, key, phase, dflt) {
    var by = o[key + 'ByPhase'];
    if (by && by.length) return num(by[Math.min(by.length, phase) - 1], dflt);
    return num(o[key], dflt) + num(o[key + 'PerPhase'], 0) * phase;
  },

  // the hurt zone with the biggest damage multiplier that the swing box touches, or null
  hurtBest: function (b, box) {
    var zones = b.data.hurt || [{ x: 0, y: 0, w: b.w, h: b.h, mult: 1 }], best = null;
    for (var i = 0; i < zones.length; i++) {
      var z = zones[i];
      if (aabb(box, { x: b.x + z.x, y: b.y + z.y, w: z.w, h: z.h }) && (!best || num(z.mult, 1) > num(best.mult, 1))) best = z;
    }
    return best;
  },

  update: function (b, dt) {
    var A = Forge.Actors, L = A.level, p = A.player, d = b.data, FX = Forge.FX, C = A.C;
    var i;
    b.anim += dt;
    if (b.hurtT > 0) b.hurtT -= dt;
    var hover = clamp(num(d.hover, 0), 0, 100);        // a flying boss still hangs within the player's reach
    b.bob = Math.sin(b.anim * 1.4) * num(d.bob, 3);
    b.y = L.floorY - b.h - hover + b.bob;
    var pcx = p.x + p.w / 2, bcx = b.x + b.w / 2;
    var ct = d.contact || { x: b.w * 0.15, y: b.h * 0.15, w: b.w * 0.7, h: b.h * 0.85 };
    b.contact = { x: b.x + ct.x, y: b.y + ct.y, w: ct.w, h: ct.h };

    if (b.hittable) b.vulnT += dt;

    if (b.dead) {
      b.deadT += dt; b.state = 'die'; b.hittable = false;
      if (Math.random() < 0.5) {
        var ex = b.x + rnd(10, b.w - 10), ey = b.y + rnd(20, b.h - 20);
        FX.burst(ex, ey, 8, { cols: ['#ff8a5c', '#ffd166', '#ffffff'], spMax: 260, g: 200, kind: 'glow', lifeMax: 0.7 });
        if (Math.random() < 0.2) { Forge.Cam.shake(4); Forge.Audio.sfx('kill'); }
      }
      if (b.deadT > 3.0 && !b._done) { b._done = true; Forge.Game.onBossDefeated(); }
      this._animate(b, dt);
      return;
    }

    // ---- asleep until the player comes near (or hurts it). Hittable all the time, so it can never be unreachable.
    if (b.state === 'sleep') {
      b.t += dt;
      if (!p.dead && (Math.abs(pcx - bcx) < num(d.wakeRange, 700) || b.hp < b.maxHp)) {
        b.state = 'intro'; b.t = 0; Forge.Audio.sfx('roar'); Forge.Cam.shake(4);
      }
      this._animate(b, dt);
      return;
    }

    // ---- phase change when hp crosses a threshold, but never before the boss has been hittable for MIN_WINDOW
    var phases = d.phases || [], frac = b.hp / b.maxHp, want = 1;
    for (i = 0; i < phases.length; i++) if (frac <= num(phases[i].below, 1.01)) want = i + 1;
    if (want > b.phase && b.state !== 'phase' && b.state !== 'intro' && b.vulnT >= this.MIN_WINDOW) {
      b.phase = want; b.state = 'phase'; b.t = 0; b.hittable = false; b.vulnT = 0; b.exposed = false; b.atk = null;
      Forge.Audio.sfx('roar'); Forge.Cam.shake(16); FX.flash(0.5, C.crust);
      FX.ring(bcx, b.y + b.h * 0.6, 20, 420, 0.9, rgba(C.crust, 0.9), 6);
      FX.burst(bcx, b.y + b.h * 0.6, 60, { cols: [C.crust, C.glow2, '#ffffff'], spMin: 100, spMax: 520, g: 200, kind: 'glow', lifeMax: 1.0 });
      A.bolts.length = 0;
    }

    b.t += dt;
    var P = this.phaseData(b);
    var face = function () { b.face = sign(pcx - bcx) || b.face; };

    if (b.state === 'intro') {
      if (b.t > num(d.introS, 2.4)) { b.state = 'idle'; b.t = 0; b.cool = 0.8; }
    } else if (b.state === 'phase') {
      if (b.t > num(d.phaseS, 1.5)) { b.state = 'idle'; b.t = 0; b.cool = 0.5; b.hittable = true; b.vulnT = 0; }
    } else if (b.state === 'idle') {
      b.exposed = false; b.hittable = true; face();
      if (d.chase) {          // optional: walk toward the player between attacks
        var dir = sign(pcx - bcx);
        if (Math.abs(pcx - bcx) > b.w * 0.55) b.x += dir * num(d.chase, 40) * dt;
      }
      b.cool -= dt;
      if (b.cool <= 0 && !p.dead) this._pick(b, P);
    } else if (b.state === 'stunned') {
      b.exposed = true; b.hittable = true;
      if (b.t > num(d.stunS, 1.5)) { b.state = 'idle'; b.t = 0; b.cool = this._cool(b, P); b.exposed = false; }
    } else if (b.atk) {
      this._runAttack(b, dt, face);
    } else { b.state = 'idle'; b.t = 0; }

    b.x = clamp(b.x, L.arenaMin, Math.max(L.arenaMin, L.arenaMax - b.w));
    this._animate(b, dt);
  },

  _cool: function (b, P) {
    var c = P.cool || [1.2, 1.8];
    return rnd(c[0], c[1]);
  },

  _pick: function (b, P) {
    var pool = P.attacks && P.attacks.length ? P.attacks : Object.keys(b.data.attacks || {});
    if (!pool.length) { b.cool = 1; return; }
    var a = pick(pool);
    if (a === b.lastAtk && Math.random() < 0.6) a = pick(pool);
    b.lastAtk = a; b.atkCount++;
    var atk = b.data.attacks[a];
    if (!atk) { Forge.err('boss has no attack "' + a + '"'); b.cool = 1; return; }
    b.state = a; b.atk = atk; b.t = 0; b.fired = {}; b.vx = 0;
    if (atk.sfx) Forge.Audio.sfx(atk.sfx);
  },

  _runAttack: function (b, dt, face) {
    var A = Forge.Actors, L = A.level, a = b.atk, p = A.player, t = b.t, i, ev;
    var pcx = p.x + p.w / 2, bcx = b.x + b.w / 2;
    if (a.face !== false && t < num(a.faceUntil, 99)) face();
    var evs = a.events || [];
    for (i = 0; i < evs.length; i++) {
      ev = evs[i];
      if (num(ev.minPhase, 1) > b.phase) continue;
      if (ev.repeat) {
        var n = Math.max(1, Math.round(this.pv(ev.repeat, 'n', b.phase, 1))), every = num(ev.repeat.every, 0.3);
        for (var k = 0; k < n; k++) {
          var key = i + ':' + k;
          if (!b.fired[key] && t >= num(ev.at, 0) + k * every) { b.fired[key] = true; this._event(b, ev); }
        }
      } else if (!b.fired[i] && t >= num(ev.at, 0)) { b.fired[i] = true; this._event(b, ev); }
    }
    var ex = a.exposed;
    b.exposed = !!(ex && t >= ex[0] && t <= ex[1]);
    // optional unhittable stretch (a "shield"), honoured only if the boss has been hittable for MIN_WINDOW first
    var inv = a.invuln;
    var wantInv = !!(inv && t >= inv[0] && t <= inv[1]);
    if (wantInv && b.hittable && b.vulnT >= this.MIN_WINDOW) { b.hittable = false; b.vulnT = 0; }
    else if (!wantInv) b.hittable = true;
    // a dash across the arena, ending in a stun if it hits the arena edge
    var mv = a.move;
    if (mv && t >= num(mv.from, 0) && t < num(mv.to, 1)) {
      var dir = mv.dir === 'player' || mv.dir === undefined ? (b.face || 1) : mv.dir;
      b.vx = lerp(b.vx, dir * this.pv(mv, 'speed', b.phase, 400), dt * 6);
      b.x += b.vx * dt;
      if (mv.dust !== false && Math.random() < 0.7) Forge.FX.dust(bcx, L.floorY, 3, Forge.pal('groundLight'));
      Forge.Cam.shake(num(mv.shake, 3));
      var lo = L.arenaMin + 20, hi = L.arenaMax - b.w - 20;
      if (b.x < lo || b.x > hi) {
        b.x = clamp(b.x, lo, Math.max(lo, hi)); b.vx = 0;
        if (mv.stun !== false) {
          b.state = 'stunned'; b.t = 0; b.atk = null; b.exposed = true;
          Forge.Cam.shake(14); Forge.Audio.sfx('thud');
          Forge.FX.dust(bcx, L.floorY, 22, Forge.pal('groundLight'));
          Forge.FX.burst(bcx, L.floorY - 60, 20, { cols: [A.C.crust, '#ffffff'], spMax: 320, g: 500, kind: 'shard' });
          return;
        }
      }
    } else if (mv) b.vx = lerp(b.vx, 0, dt * 6);
    if (t >= this.pv(a, 'dur', b.phase, 1.5)) {
      if (mv && mv.stunEnd) { b.state = 'stunned'; b.t = 0; b.atk = null; b.exposed = true; b.vx = 0; return; }
      b.state = 'idle'; b.t = 0; b.atk = null; b.exposed = false; b.hittable = true; b.vx = 0;
      b.cool = this._cool(b, this.phaseData(b));
    }
  },

  _event: function (b, ev) {
    var A = Forge.Actors, L = A.level, p = A.player, FX = Forge.FX, C = A.C, ph = b.phase;
    var bcx = b.x + b.w / 2, pcx = p.x + p.w / 2, i;
    switch (ev['do']) {
      case 'wave': {
        var dirs = ev.dir === 'both' || ev.dir === undefined ? [-1, 1] : [ev.dir];
        var sp = this.pv(ev, 'speed', ph, 340);
        for (i = 0; i < dirs.length; i++) A.spawnWave(bcx + dirs[i] * num(ev.ox, 60), dirs[i], sp);
        FX.ring(bcx, L.floorY, 10, 180, 0.5, rgba(C.glow, 0.9), 5);
        FX.dust(bcx, L.floorY, 26, Forge.pal('groundLight'));
        break;
      }
      case 'debris': A.spawnDebris(bcx, Math.round(this.pv(ev, 'n', ph, 6))); break;
      case 'pillar': {
        var n = Math.round(this.pv(ev, 'n', ph, 3));
        for (i = 0; i < n; i++) {
          var tx = clamp(pcx + rnd(-num(ev.spread, 260), num(ev.spread, 260)) + i * 30, L.arenaMin, L.arenaMax);
          A.spawnPillar(tx, i * num(ev.stagger, 0.16));
        }
        break;
      }
      case 'shoot': {
        var cnt = Math.max(1, Math.round(this.pv(ev, 'count', ph, 1)));
        var oy = b.y + num(ev.oy, 46), ang0;
        if (ev.aim === undefined || ev.aim === 'player') ang0 = Math.atan2((p.y + p.h / 2) - (b.y + num(ev.aimY, 40)), pcx - bcx);
        else ang0 = num(ev.aim, 0) * (b.face < 0 && ev.mirror !== false ? -1 : 1);
        if (ev.aim !== undefined && ev.aim !== 'player' && b.face < 0 && ev.mirror !== false) ang0 = Math.PI - num(ev.aim, 0);
        var spd = this.pv(ev, 'speed', ph, 300);
        for (i = 0; i < cnt; i++) {
          var a = ang0 + (i - (cnt - 1) / 2) * num(ev.spread, 0.28);
          A.shoot({ x: bcx + Math.cos(a) * num(ev.out, 40) + num(ev.ox, 0), y: oy, vx: Math.cos(a) * spd, vy: Math.sin(a) * spd + num(ev.vyBias, 0),
            g: num(ev.g, 200), life: num(ev.life, 3.4), dmg: num(ev.dmg, 1), size: num(ev.size, 7) });
        }
        FX.burst(bcx, oy, 10, { cols: [C.glow2, '#ffffff'], spMax: 220, g: 100, kind: 'spark', lifeMax: 0.35 });
        if (ev.sfx === undefined) Forge.Audio.sfx('shoot');
        break;
      }
      case 'summon': {
        var kinds = ev.kinds, list = Array.isArray(kinds) ? kinds : null;
        if (!list && kinds) { var ks = Object.keys(kinds).map(Number).sort(function (a, b2) { return a - b2; }); for (i = 0; i < ks.length; i++) if (ks[i] <= ph) list = kinds[ks[i]]; }
        if (!list || !list.length) break;
        var cn = Math.round(this.pv(ev, 'n', ph, 2));
        for (i = 0; i < cn; i++) {
          var kind = pick(list), def = Forge.enemyDef(kind);
          if (!def) continue;
          var sx = clamp(pcx + rnd(-num(ev.spread, 320), num(ev.spread, 320)), L.arenaMin + 40, L.arenaMax - 80);
          var e = A.spawnEnemy(kind, sx, def.fly ? L.floorY - num(ev.flyHeight, 170) : L.floorY);
          if (e) e.spawnT = 0.6;
          FX.ring(sx, L.floorY - 20, 6, 70, 0.6, rgba(C.crust, 0.9), 3);
          FX.burst(sx, L.floorY - 20, 16, { cols: [C.crust, C.glow2], spMax: 240, g: 200, kind: 'spark' });
        }
        break;
      }
      default: break;                // 'fx' (or no type): only the shared fields below
    }
    if (ev.sfx) Forge.Audio.sfx(ev.sfx);
    if (ev.shake) Forge.Cam.shake(ev.shake);
    if (ev.flash) FX.flash(ev.flash, C.glow);
    if (ev.stop) FX.stop(ev.stop);
  },

  hit: function (b, dmg, fromX, dir, box) {
    if (!b.hittable || b.dead) return;
    var z = this.hurtBest(b, box) || {}, mult = num(z.mult, 1), FX = Forge.FX, C = Forge.Actors.C, big = mult > 1;
    b.hp -= dmg * mult; b.hurtT = 0.12;
    if (b.state === 'sleep') { b.state = 'intro'; b.t = 0; }
    FX.stop(big ? 0.09 : 0.055); Forge.Cam.shake(big ? 8 : 5);
    Forge.Audio.sfx(big ? 'bossHit' : 'hit');
    var hx = fromX + dir * 20, hy = b.y + b.h * 0.55;
    FX.burst(hx, hy, big ? 22 : 12, { ang: dir > 0 ? 0 : Math.PI, spread: 1.2, cols: ['#ffffff', C.crust, C.glow2], spMin: 60, spMax: 340, g: 400, kind: 'spark', lifeMax: 0.5 });
    FX.ring(hx, hy, 4, big ? 56 : 34, 0.26, 'rgba(255,255,255,0.85)', 2);
    if (big) FX.text(hx, hy - 30, z.label || 'CRIT', Forge.pal('coin'), 16);
    if (b.hp <= 0) {
      b.hp = 0; b.dead = true; b.deadT = 0; b.state = 'die'; b.atk = null; b.hittable = false;
      Forge.Audio.sfx('roar'); Forge.Cam.shake(20); FX.flash(0.6, '#ffffff'); FX.slow(1.4, 0.4);
      var sc = num(b.data.score, 2000);
      Forge.Game.stats.score += sc;
      FX.text(b.x + b.w / 2, b.y + 40, '+' + sc, Forge.pal('coin'), 26);
      Forge.Game.stats.kills++;
    }
  },

  _animate: function (b, dt) {
    if (b.data.animate) {
      try { b.data.animate(b, dt, Forge.Game.makeEnv()); } catch (e) { Forge.err('boss.animate: ' + e); b.data.animate = null; }
    }
  }
};
