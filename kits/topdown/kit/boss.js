/* ============================================================
   FORGE top-down kit - boss.js
   The boss framework: a boss is DATA (content/boss.js): phases
   (by health) pick attacks, and an attack is a timeline of events
   (shoot, ring, slam, summon, a dash) that the kit runs.
   The kit keeps it fair (rule 5): the boss can always be reached,
   it can be hurt by the ordinary shot during its hittable
   windows, and every unhittable stretch is followed by at least
   1.5 s of hittable time.
   ============================================================ */
"use strict";

Forge.BOSS_DEFAULTS = {
  name: 'THE BOSS', w: 92, h: 92, hp: 60, color: '#a03060', score: 1000, contactDmg: 1,
  move: 'chase', speed: 55, keep: 150,          // 'chase' walks toward the player until `keep` px away; 'orbit' circles the player; 'still' stays put
  introS: 1.2, phaseS: 1.2,                     // seconds unhittable at the start and at each phase change (never more than 1.5)
  phases: [{ below: 1.01, cool: [1.3, 2.0], attacks: ['spray'] }],
  attacks: { spray: { dur: 1.6, events: [{ at: 0.3, do: 'shoot', aim: 'player', count: 3, spread: 0.3, speed: 220, repeat: { n: 2, every: 0.4 } }] } }
};
Forge.MIN_WINDOW = 1.5;          // seconds the boss stays hittable after any unhittable stretch (rule 5)

Forge.Boss = {
  def: function () {
    var raw = Forge.content.boss || {}, d = {}, k;
    for (k in Forge.BOSS_DEFAULTS) d[k] = Forge.BOSS_DEFAULTS[k];
    for (k in raw) d[k] = raw[k];
    d.introS = Math.min(num(d.introS, 1.2), Forge.MIN_WINDOW);
    d.phaseS = Math.min(num(d.phaseS, 1.2), Forge.MIN_WINDOW);
    return d;
  },

  spawn: function (R) {
    var d = this.def(), A = Forge.Actors;
    var hp = Math.max(1, Math.ceil(num(d.hp, 60) * num(Forge.FEEL.bossHpMul, 1)));
    var b = { name: d.name, data: d, x: R.bossAt.x, y: R.bossAt.y, w: d.w, h: d.h, hp: hp, maxHp: hp, phase: 0, hittable: false, dead: false, state: 'intro',
      t: 0, stateT: 0, cd: 1, atk: null, atkName: '', atkT: 0, queue: [], hurtT: 0, face: 0, vx: 0, vy: 0, window: 0, invulnOk: false, dashAng: 0, color: d.color };
    A.boss = b;
    A.syncGood(b);
    Forge.Audio.sfx('roar'); Forge.Cam.shake(10); Forge.FX.flash(0.25, '#ffffff');
    Forge.Audio.playMusic('boss');
    Forge.Game.bossBarT = 0;
    return b;
  },

  phaseOf: function (b) {
    var ph = b.data.phases, f = b.hp / b.maxHp, idx = 0;
    for (var i = 0; i < ph.length; i++) if (f <= num(ph[i].below, 1.01)) idx = i;
    return idx;
  },
  curPhase: function (b) { return b.data.phases[Math.min(b.phase, b.data.phases.length - 1)] || { cool: [1.2, 1.8], attacks: [] }; },

  // numbers may grow with the phase: n / count / speed / r  (nPerPhase, nByPhase ...)
  P: function (b, ev, key, dflt) {
    var by = ev[key + 'ByPhase'], per = ev[key + 'PerPhase'];
    if (by && by.length) return num(by[Math.min(b.phase, by.length - 1)], dflt);
    return num(ev[key], dflt) + num(per, 0) * b.phase;
  },

  update: function (b, dt) {
    var A = Forge.Actors, p = A.player, d = b.data, W = Forge.World, R = A.room, F = Forge.FEEL;
    if (b.dead) { b.stateT += dt; return; }
    b.t += dt; b.stateT += dt;
    if (b.hurtT > 0) b.hurtT -= dt;
    var dx = p.x - b.x, dy = p.y - b.y, dist = Math.hypot(dx, dy) || 1, toP = Math.atan2(dy, dx);
    var mvx = 0, mvy = 0, spd = num(d.speed, 55) * num(F.enemySpeedMul, 1);
    var ph = this.curPhase(b);
    if (num(ph.speed, 0)) spd = num(ph.speed, spd) * num(F.enemySpeedMul, 1);
    var invulnNow = false;

    if (b.state === 'intro') {
      b.face = toP;
      if (b.stateT >= d.introS) { b.state = 'idle'; b.stateT = 0; b.cd = 0.5; }
      invulnNow = true;
    } else if (b.state === 'phase') {
      invulnNow = true;
      if (b.stateT >= d.phaseS) { b.state = 'idle'; b.stateT = 0; b.cd = 0.6; }
    } else {
      // a new phase only starts when the boss has been hittable for the whole minimum window
      var want = this.phaseOf(b);
      if (want > b.phase && b.window >= Forge.MIN_WINDOW && !p.dead) { this.changePhase(b, want); invulnNow = true; }
      else if (b.state === 'idle') {
        b.face = toP;
        var mode = ph.move || d.move;
        if (!p.dead) {
          if (mode === 'chase' && dist > num(d.keep, 150)) { mvx = dx / dist * spd; mvy = dy / dist * spd; }
          else if (mode === 'orbit') { var a = toP + (dist < num(d.keep, 150) ? 2.3 : 1.2) * (Math.floor(b.t / 3) % 2 ? 1 : -1); mvx = Math.cos(a) * spd; mvy = Math.sin(a) * spd; }
          else if (mode === 'chase' && dist < num(d.keep, 150) * 0.6) { mvx = -dx / dist * spd * 0.6; mvy = -dy / dist * spd * 0.6; }
        }
        b.cd -= dt;
        if (b.cd <= 0 && !p.dead) this.startAttack(b, ph);
      } else if (b.state === 'attack') {
        var at = b.atk;
        b.atkT += dt;
        if (at.faceUntil === undefined || b.atkT < at.faceUntil) b.face = toP;
        while (b.queue.length && b.queue[0].at <= b.atkT) this.fire(b, b.queue.shift());
        if (at.move && b.atkT >= num(at.move.from, 0) && b.atkT <= num(at.move.to, at.dur)) {
          if (!b.dashSet) { b.dashSet = true; b.dashAng = at.move.aim === undefined || at.move.aim === 'player' ? toP : num(at.move.aim, 0); }
          mvx = Math.cos(b.dashAng) * num(at.move.speed, 300); mvy = Math.sin(b.dashAng) * num(at.move.speed, 300);
          b.face = b.dashAng;
        }
        if (at.invuln && b.atkT >= at.invuln[0] && b.atkT <= at.invuln[1]) {
          if (b.atkT - dt < at.invuln[0]) b.invulnOk = b.window >= Forge.MIN_WINDOW;      // an unhittable stretch only starts after a full window
          invulnNow = b.invulnOk;
        }
        if (b.atkT >= at.dur) { b.state = 'idle'; b.stateT = 0; b.atk = null; b.cd = Forge.Actors.cool(ph.cool, 1.5); }
      }
    }
    b.hittable = !invulnNow;
    if (b.hittable) b.window += dt; else b.window = 0;
    // move, with the walls (the boss stays inside its room and can always be shot)
    var box = { x: b.x, y: b.y, w: b.w * 0.6, h: b.h * 0.6 };
    var hit = W.move(R, box, mvx * dt, mvy * dt);
    b.x = box.x; b.y = box.y;
    if ((hit.x || hit.y) && b.atk && b.atk.move && b.state === 'attack') {       // a dash into a wall ends the attack
      Forge.Cam.shake(9); Forge.Audio.sfx('slam'); Forge.FX.burst(b.x, b.y, 14, { col: '#ffffff', spMax: 260 });
      if (b.atkT < b.atk.dur - 0.5) b.atkT = b.atk.dur - 0.5;
      b.atk.move = null;
    }
    // touching the boss hurts
    if (!p.dead && b.state !== 'dead' && dist < (Math.max(b.w, b.h) * 0.42 + p.w * 0.4)) A.hurtPlayer(num(d.contactDmg, 1), b.x, b.y);
  },

  startAttack: function (b, ph) {
    var d = b.data, names = ph.attacks && ph.attacks.length ? ph.attacks : Object.keys(d.attacks);
    var name = names[Math.floor(Math.random() * names.length)], at = d.attacks[name];
    if (!at) { Forge.err('boss attack "' + name + '" is not defined'); b.cd = 1; return; }
    b.atk = at; b.atkName = name; b.atkT = 0; b.state = 'attack'; b.stateT = 0; b.dashSet = false; b.queue = [];
    at = { dur: num(at.dur, 1.5), events: at.events || [], move: at.move ? JSON.parse(JSON.stringify(at.move)) : null, invuln: at.invuln, faceUntil: at.faceUntil, sfx: at.sfx };
    b.atk = at;
    at.dur = this.P(b, d.attacks[name], 'dur', at.dur);
    for (var i = 0; i < at.events.length; i++) {
      var ev = at.events[i];
      if (ev.minPhase !== undefined && b.phase < ev.minPhase) continue;
      var rep = ev.repeat ? Math.max(0, Math.floor(this.P(b, ev.repeat, 'n', 0))) : 0, every = ev.repeat ? num(ev.repeat.every, 0.3) : 0;
      for (var k = 0; k <= rep; k++) b.queue.push({ at: num(ev.at, 0) + k * every, ev: ev, k: k });
    }
    b.queue.sort(function (a, c) { return a.at - c.at; });
    if (at.sfx) Forge.Audio.sfx(at.sfx);
  },

  fire: function (b, q) {
    var ev = q.ev, A = Forge.Actors, p = A.player, k = q.k, i;
    var P = function (key, dflt) { return Forge.Boss.P(b, ev, key, dflt); };
    var toP = Math.atan2(p.y - b.y, p.x - b.x), r0 = Math.max(b.w, b.h) * 0.45;
    switch (ev.do) {
      case 'shoot': {
        var base = ev.aim === undefined || ev.aim === 'player' ? toP : num(ev.aim, 0), n = Math.max(1, Math.floor(P('count', 1))), sp = num(ev.spread, 0.25);
        base += num(ev.rot, 0) * k;
        for (i = 0; i < n; i++) { var a = base + (n > 1 ? (i - (n - 1) / 2) * sp : 0); A.spawnBullet({ x: b.x + Math.cos(a) * r0, y: b.y + Math.sin(a) * r0, ang: a, speed: P('speed', 220), size: num(ev.size, 7), dmg: num(ev.dmg, 1), life: num(ev.life, 3.4), col: ev.color }); }
        Forge.Audio.sfx('shoot'); break;
      }
      case 'ring': case 'spiral': {
        var m = Math.max(2, Math.floor(P('count', 10))), off = num(ev.offset, 0) + num(ev.rot, 0) * k + (ev.aim === 'player' ? toP : 0);
        for (i = 0; i < m; i++) { var a2 = off + (i / m) * 6.2832; A.spawnBullet({ x: b.x + Math.cos(a2) * r0, y: b.y + Math.sin(a2) * r0, ang: a2, speed: P('speed', 190), size: num(ev.size, 6), dmg: num(ev.dmg, 1), life: num(ev.life, 3.6), col: ev.color }); }
        Forge.Audio.sfx('shoot'); break;
      }
      case 'slam': {
        var cnt = Math.max(1, Math.floor(P('n', 1))), at = ev.target || 'player';
        for (i = 0; i < cnt; i++) {
          var zx = b.x, zy = b.y;
          if (at === 'player') { zx = p.x + (i ? rnd(-1, 1) * num(ev.scatter, 110) : 0); zy = p.y + (i ? rnd(-1, 1) * num(ev.scatter, 110) : 0); }
          else if (at === 'random') { zx = rnd(100, Forge.VW - 100); zy = rnd(100, Forge.VH - 100); }
          else if (typeof at === 'object') { zx = at.x; zy = at.y; }
          zx = clamp(zx, 40, Forge.VW - 40); zy = clamp(zy, 40, Forge.VH - 40);
          A.zones.push({ x: zx, y: zy, r: P('r', 70), t: -i * num(ev.stagger, 0.12), delay: num(ev.delay, 0.8), dmg: num(ev.dmg, 1), blown: false });
        }
        Forge.Audio.sfx('telegraph'); break;
      }
      case 'summon': {
        var kinds = ev.kinds || [], list = Array.isArray(kinds) ? kinds : (kinds[b.phase + 1] || kinds[1] || []), cn = Math.max(1, Math.floor(P('n', 2)));
        var alive = 0; for (i = 0; i < A.enemies.length; i++) if (!A.enemies[i].dead) alive++;
        for (i = 0; i < cn && alive < 9 && list.length; i++) {
          var ang = rnd(0, 6.28), e = A.spawnEnemy(list[Math.floor(Math.random() * list.length)], b.x + Math.cos(ang) * 90, b.y + Math.sin(ang) * 90, { spawnT: 0.6 });
          if (e) { Forge.World.unstick(A.room, e); alive++; }
        }
        Forge.Audio.sfx('spawn'); break;
      }
    }
    if (ev.sfx) Forge.Audio.sfx(ev.sfx);
    if (ev.shake) Forge.Cam.shake(ev.shake);
    if (ev.flash) Forge.FX.flash(ev.flash, ev.flashColor);
    if (ev.stop) Forge.FX.stop(ev.stop);
  },

  changePhase: function (b, to) {
    var A = Forge.Actors;
    b.phase = to; b.state = 'phase'; b.stateT = 0; b.atk = null; b.queue = [];
    A.bullets.length = 0; A.zones.length = 0;
    Forge.Audio.sfx('roar'); Forge.Cam.shake(12); Forge.FX.flash(0.35, '#ffffff'); Forge.FX.stop(0.12);
    Forge.FX.ring(b.x, b.y, 10, 260, 0.6, b.color || '#ffffff', 5);
    var ph = this.curPhase(b);
    if (ph.summon) {
      var list = ph.summon.kinds || [], n = Math.floor(num(ph.summon.n, 2));
      for (var i = 0; i < n && list.length; i++) { var a = rnd(0, 6.28), e = A.spawnEnemy(list[i % list.length], b.x + Math.cos(a) * 100, b.y + Math.sin(a) * 100, { spawnT: 0.8 }); if (e) Forge.World.unstick(A.room, e); }
    }
    Forge.Game.bossBarT = Math.max(Forge.Game.bossBarT, 0.5);
  },

  hit: function (b, dmg, bolt) {
    if (b.dead) return;
    if (!b.hittable) {                              // the shot rings off (phase changes and intro only; never longer than 1.5 s)
      Forge.FX.burst(bolt.x, bolt.y, 4, { col: '#aab6c8', spMax: 140, lifeMax: 0.25 }); Forge.Audio.sfx('ui');
      return;
    }
    b.hp -= num(dmg, 1); b.hurtT = 0.12;
    Forge.Audio.sfx('bossHit'); Forge.Cam.shake(2); Forge.FX.stop(0.03);
    Forge.FX.burst(bolt.x, bolt.y, 6, { cols: [Forge.pal('bolt'), '#ffffff'], spMax: 220, lifeMax: 0.4 });
    Forge.FX.text(bolt.x, bolt.y - 14, Math.round(dmg), '#ffffff', 15);
    Forge.Game.stats.score += 2;
    if (b.hp <= 0) { b.hp = 0; this.die(b); }
  },

  die: function (b) {
    var A = Forge.Actors, G = Forge.Game;
    b.dead = true; b.state = 'dead'; b.hittable = false; b.stateT = 0;
    A.bullets.length = 0; A.zones.length = 0;
    for (var i = 0; i < A.enemies.length; i++) if (!A.enemies[i].dead) { A.enemies[i].dead = true; A.enemies[i].stateT = 0; }
    G.stats.score += num(b.data.score, 1000); G.stats.kills++;
    Forge.Audio.sfx('victory'); Forge.FX.flash(0.8, '#ffffff'); Forge.Cam.shake(14); Forge.FX.stop(0.2);
    for (var j = 0; j < 46; j++) Forge.FX.add({ x: b.x + rnd(-b.w / 2, b.w / 2), y: b.y + rnd(-b.h / 2, b.h / 2), vx: rnd(-260, 260), vy: rnd(-260, 260), life: rnd(0.8, 1.8), size: rnd(2, 6), col: pick([Forge.pal('coin'), '#ffffff', b.color || '#ff8888']), g: 60, kind: 'glow' });
    for (var g = 0; g < 8; g++) A.spawnPickup('gold', b.x, b.y, 2);
    A.clearRoom(A.room);
    G.onBossDefeated();
  }
};
